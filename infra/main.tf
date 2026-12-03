# SYNQ AWS ECS/Fargate deployment.
#
# This configuration has been validated with Terraform and applied against
# the target AWS account in ap-south-1. Account-specific values (VPC, subnets,
# ECR image, and sensitive credentials) are supplied outside this file via
# terraform.tfvars / TF_VAR_* and AWS credential resolution.
# Review the plan before future applies.

terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

variable "aws_region" {
  default = "ap-south-1"
}

variable "container_image" {
  description = "ECR image URI for the airw app, e.g. <account>.dkr.ecr.<region>.amazonaws.com/airw:latest"
  type        = string
}

variable "anthropic_api_key" {
  description = "Passed via AWS Secrets Manager in a real deployment — placeholder var here"
  type        = string
  sensitive   = true
}

resource "aws_secretsmanager_secret" "anthropic_api_key" {
  name = "airw/anthropic-api-key"
}

resource "aws_secretsmanager_secret_version" "anthropic_api_key" {
  secret_id     = aws_secretsmanager_secret.anthropic_api_key.id
  secret_string = var.anthropic_api_key
}

# API keys for the write routes (app/api/security.py, review item #1).
# The app fails closed (503 on POST/DELETE) if neither is set.
variable "synq_api_keys" {
  description = "Comma-separated user API keys for POST /research. Pass via TF_VAR_synq_api_keys; never commit a real value."
  type        = string
  sensitive   = true

  validation {
    condition     = length(trimspace(var.synq_api_keys)) > 0
    error_message = "synq_api_keys must not be empty."
  }
}

variable "synq_admin_api_key" {
  description = "Admin API key (required for DELETE /research/{id}). Pass via TF_VAR_synq_admin_api_key; never commit a real value."
  type        = string
  sensitive   = true

  validation {
    condition     = length(trimspace(var.synq_admin_api_key)) > 0
    error_message = "synq_admin_api_key must not be empty."
  }
}

resource "aws_secretsmanager_secret" "synq_api_keys" {
  name = "airw/synq-api-keys"
}

resource "aws_secretsmanager_secret_version" "synq_api_keys" {
  secret_id     = aws_secretsmanager_secret.synq_api_keys.id
  secret_string = var.synq_api_keys
}

resource "aws_secretsmanager_secret" "synq_admin_api_key" {
  name = "airw/synq-admin-api-key"
}

resource "aws_secretsmanager_secret_version" "synq_admin_api_key" {
  secret_id     = aws_secretsmanager_secret.synq_admin_api_key.id
  secret_string = var.synq_admin_api_key
}

# Optional Gemini key (review item #5). The Bedrock path is blocked at the
# account level, so production can use LLM_BACKEND=gemini instead: set
# llm_backend = "gemini" and this key. When the key is empty, no secret is
# created and GEMINI_API_KEY is not injected.
variable "gemini_api_key" {
  description = "Optional. Gemini API key; pass via TF_VAR_gemini_api_key. Leave empty to not create the secret."
  type        = string
  sensitive   = true
  default     = ""
}

variable "gemini_model" {
  description = "Gemini model id used when llm_backend = \"gemini\""
  type        = string
  default     = "gemini-3.6-flash"
}

locals {
  # Only whether a key is set is revealed here, never the key itself.
  gemini_enabled = nonsensitive(var.gemini_api_key != "")
}

resource "aws_secretsmanager_secret" "gemini_api_key" {
  count = local.gemini_enabled ? 1 : 0
  name  = "airw/gemini-api-key"
}

resource "aws_secretsmanager_secret_version" "gemini_api_key" {
  count         = local.gemini_enabled ? 1 : 0
  secret_id     = aws_secretsmanager_secret.gemini_api_key[0].id
  secret_string = var.gemini_api_key
}

# Pluggable search providers (Phase 3, item B). All optional. The keys are
# sensitive: each one gets a Secrets Manager secret, injected into the task
# only when it is set. SEARCH_PROVIDERS and SEARXNG_URL are plain settings.
variable "search_providers" {
  description = "Optional. Comma-separated: searxng, semantic_scholar, pubmed, tavily, brave. Empty = none."
  type        = string
  default     = ""
}

variable "searxng_url" {
  description = "Optional. Base URL of a SearXNG instance with JSON output enabled."
  type        = string
  default     = ""
}

variable "github_token" {
  description = "Optional. GitHub token for authenticated (higher-rate-limit) repository search."
  type        = string
  sensitive   = true
  default     = ""
}

variable "semantic_scholar_api_key" {
  description = "Optional. Semantic Scholar API key (works without one, at a lower rate limit)."
  type        = string
  sensitive   = true
  default     = ""
}

variable "ncbi_api_key" {
  description = "Optional. NCBI E-utilities key for PubMed (works without one, at a lower rate limit)."
  type        = string
  sensitive   = true
  default     = ""
}

variable "tavily_api_key" {
  description = "Optional. Tavily API key; required for the tavily provider."
  type        = string
  sensitive   = true
  default     = ""
}

variable "brave_search_api_key" {
  description = "Optional. Brave Search API key; required for the brave provider."
  type        = string
  sensitive   = true
  default     = ""
}

locals {
  # Only whether each key is set is revealed, never the key itself.
  optional_secret_settings = {
    github_token             = { env = "GITHUB_TOKEN", enabled = nonsensitive(var.github_token != "") }
    semantic_scholar_api_key = { env = "SEMANTIC_SCHOLAR_API_KEY", enabled = nonsensitive(var.semantic_scholar_api_key != "") }
    ncbi_api_key             = { env = "NCBI_API_KEY", enabled = nonsensitive(var.ncbi_api_key != "") }
    tavily_api_key           = { env = "TAVILY_API_KEY", enabled = nonsensitive(var.tavily_api_key != "") }
    brave_search_api_key     = { env = "BRAVE_SEARCH_API_KEY", enabled = nonsensitive(var.brave_search_api_key != "") }
  }
  optional_secret_values = {
    github_token             = var.github_token
    semantic_scholar_api_key = var.semantic_scholar_api_key
    ncbi_api_key             = var.ncbi_api_key
    tavily_api_key           = var.tavily_api_key
    brave_search_api_key     = var.brave_search_api_key
  }
  enabled_optional_secrets = { for k, v in local.optional_secret_settings : k => v if v.enabled }
}

resource "aws_secretsmanager_secret" "optional" {
  for_each = local.enabled_optional_secrets
  name     = "airw/${replace(each.key, "_", "-")}"
}

resource "aws_secretsmanager_secret_version" "optional" {
  for_each      = local.enabled_optional_secrets
  secret_id     = aws_secretsmanager_secret.optional[each.key].id
  secret_string = local.optional_secret_values[each.key]
}

# The RDS master password (review item #11). It is NOT a Terraform variable:
# it lives in a Secrets Manager secret created once by hand (README "Deploying
# from CI"), so a full plan never needs the real value passed in and never
# drifts. The instance ignores later password changes (rotate in RDS/Secrets
# Manager, not here).
data "aws_secretsmanager_secret_version" "rds_master_password" {
  secret_id = "airw/rds-master-password"
}

# POSTGRES_DSN for the Postgres job/trace/memory/vector stores (review item
# #6), built from the RDS endpoint + the master password secret above and
# kept in Secrets Manager instead of a plain task-definition env var.
# var.postgres_dsn, if set, overrides it (e.g. an external database). Only
# USED when a *_backend variable below is set to postgres/pgvector; defaults
# stay sqlite/faiss.
resource "aws_secretsmanager_secret" "postgres_dsn" {
  name = "airw/postgres-dsn"
}

resource "aws_secretsmanager_secret_version" "postgres_dsn" {
  secret_id = aws_secretsmanager_secret.postgres_dsn.id
  secret_string = (var.postgres_dsn != "" ? var.postgres_dsn :
  "postgresql://${aws_db_instance.airw_postgres.username}:${urlencode(data.aws_secretsmanager_secret_version.rds_master_password.secret_string)}@${aws_db_instance.airw_postgres.endpoint}/${aws_db_instance.airw_postgres.db_name}?sslmode=require")
}

locals {
  base_task_secrets = [
    {
      name      = "ANTHROPIC_API_KEY"
      valueFrom = aws_secretsmanager_secret.anthropic_api_key.arn
    },
    {
      name      = "SYNQ_API_KEYS"
      valueFrom = aws_secretsmanager_secret.synq_api_keys.arn
    },
    {
      name      = "SYNQ_ADMIN_API_KEY"
      valueFrom = aws_secretsmanager_secret.synq_admin_api_key.arn
    },
    {
      name      = "POSTGRES_DSN"
      valueFrom = aws_secretsmanager_secret.postgres_dsn.arn
    },
  ]
  gemini_task_secrets = [
    for s in aws_secretsmanager_secret.gemini_api_key : { name = "GEMINI_API_KEY", valueFrom = s.arn }
  ]
  optional_task_secrets = [
    for k, s in aws_secretsmanager_secret.optional : { name = local.optional_secret_settings[k].env, valueFrom = s.arn }
  ]
  task_secrets = concat(local.base_task_secrets, local.gemini_task_secrets, local.optional_task_secrets)
  readable_secret_arns = concat(
    [
      aws_secretsmanager_secret.anthropic_api_key.arn,
      aws_secretsmanager_secret.synq_api_keys.arn,
      aws_secretsmanager_secret.synq_admin_api_key.arn,
      aws_secretsmanager_secret.postgres_dsn.arn,
    ],
    aws_secretsmanager_secret.gemini_api_key[*].arn,
    [for s in aws_secretsmanager_secret.optional : s.arn],
  )
}

resource "aws_ecs_cluster" "airw" {
  name = "airw-cluster"

  # Review item #19: publishes RunningTaskCount/DesiredTaskCount for the
  # "running below desired" alarm. Small extra CloudWatch cost.
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

# Task role: what the running container is allowed to call. Includes the
# Bedrock invoke permission for the Phase 4 BedrockLLM swap
# (app/adapters/llm.py) — grant only if VECTOR_STORE_BACKEND selection
# actually uses LLM_BACKEND=bedrock; harmless but unnecessary otherwise.
resource "aws_iam_role" "airw_task_role" {
  name = "airw-ecs-task-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
    }]
  })
}

data "aws_caller_identity" "current" {}

resource "aws_iam_role_policy" "airw_bedrock_invoke" {
  name = "airw-bedrock-invoke"
  role = aws_iam_role.airw_task_role.id

  # Newer Claude models on Bedrock in this account (e.g. Sonnet 4.6) are
  # INFERENCE_PROFILE-only — invoke_model against the bare foundation-model
  # id fails validation; the app must call through an inference profile
  # (e.g. "global.anthropic.claude-sonnet-4-6") instead. That targets a
  # separate `inference-profile` resource type from the underlying
  # `foundation-model` resource it routes to, so both need to be granted —
  # the foundation-model resource with a wildcard region (profiles can
  # route across regions) and the inference-profile resource scoped to
  # this account.
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
      Resource = [
        "arn:aws:bedrock:*::foundation-model/anthropic.*",
        "arn:aws:bedrock:*:${data.aws_caller_identity.current.account_id}:inference-profile/*",
      ]
    }]
  })
}

# Execution role: what ECS itself needs (pull image, read secrets, write logs).
resource "aws_iam_role" "airw_execution_role" {
  name = "airw-ecs-execution-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "airw_execution_managed" {
  role       = aws_iam_role.airw_execution_role.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "airw_execution_secrets" {
  name = "airw-read-secrets"
  role = aws_iam_role.airw_execution_role.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = local.readable_secret_arns
    }]
  })
}

# ECS uses this log group via the awslogs driver. Create it explicitly so
# tasks can start successfully instead of failing during log-stream setup.
resource "aws_cloudwatch_log_group" "airw_api" {
  name              = "/ecs/airw-api"
  retention_in_days = 7
}

resource "aws_ecs_task_definition" "airw_api" {
  family                   = "airw-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "512"
  memory                   = "1024"
  task_role_arn            = aws_iam_role.airw_task_role.arn
  execution_role_arn       = aws_iam_role.airw_execution_role.arn

  container_definitions = jsonencode([
    {
      name         = "airw-api"
      image        = var.container_image
      portMappings = [{ containerPort = 8000, protocol = "tcp" }]

      environment = [
        { name = "VECTOR_STORE_BACKEND", value = var.vector_store_backend },
        { name = "MEMORY_STORE_BACKEND", value = var.memory_store_backend },
        { name = "JOB_STORE_BACKEND", value = var.job_store_backend },
        { name = "TRACE_STORE_BACKEND", value = var.trace_store_backend },
        { name = "GRAPH_STORE_BACKEND", value = var.graph_store_backend },
        { name = "LLM_BACKEND", value = var.llm_backend },
        { name = "GEMINI_MODEL", value = var.gemini_model },
        { name = "SEARCH_PROVIDERS", value = var.search_providers },
        { name = "SEARXNG_URL", value = var.searxng_url },
      ]

      secrets = local.task_secrets

      logConfiguration = {
        logDriver = "awslogs"

        options = {
          "awslogs-group"         = "/ecs/airw-api"
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "airw"
        }
      }
    }
  ])
}

variable "vector_store_backend" {
  default = "faiss" # set to "pgvector" once Postgres/pgvector is provisioned and reachable
}

variable "memory_store_backend" {
  default = "sqlite" # set to "postgres" once Postgres is provisioned and reachable
}

variable "graph_store_backend" {
  # NetworkXGraphStore is in-memory and re-seeded from a fixed local
  # corpus on every task start (see app/core/graph.py:_ensure_corpus_seeded)
  # — it holds no state that needs to survive an ECS task restart, so
  # there's nothing lost by it being ephemeral. Neo4jGraphStore is written
  # against the real driver but has no server deployed anywhere in this
  # configuration; setting this to "neo4j" without also deploying and
  # wiring NEO4J_URI/NEO4J_PASSWORD to a real reachable Neo4j instance
  # makes the app try to connect to localhost:7687 inside the container
  # and fail every /research run at the run_agents stage. Only change
  # this to "neo4j" once a real Neo4j server is provisioned and its
  # connection details are added to this task definition's environment.
  default = "networkx"
}

variable "llm_backend" {
  # anthropic (needs anthropic_api_key) | gemini (needs gemini_api_key) |
  # bedrock (needs model access on the AWS account — currently blocked).
  default = "anthropic"

  validation {
    condition     = contains(["anthropic", "gemini", "bedrock"], var.llm_backend)
    error_message = "llm_backend must be anthropic, gemini or bedrock."
  }
}

variable "job_store_backend" {
  description = "sqlite (default, ephemeral on Fargate) | postgres (RDS via POSTGRES_DSN; runs survive redeploys)"
  default     = "sqlite"

  validation {
    condition     = contains(["sqlite", "postgres"], var.job_store_backend)
    error_message = "job_store_backend must be sqlite or postgres."
  }
}

variable "trace_store_backend" {
  description = "sqlite (default) | postgres (RDS via POSTGRES_DSN)"
  default     = "sqlite"

  validation {
    condition     = contains(["sqlite", "postgres"], var.trace_store_backend)
    error_message = "trace_store_backend must be sqlite or postgres."
  }
}

variable "postgres_dsn" {
  description = "Optional override for the generated airw/postgres-dsn secret (by default built from the RDS instance)"
  default     = ""
  sensitive   = true
}

variable "vpc_subnet_ids" {
  description = "REQUIRED before apply — fill in real subnet IDs for your VPC"
  type        = list(string)
  default     = []
}

resource "aws_ecs_service" "airw_api" {
  name            = "airw-api"
  cluster         = aws_ecs_cluster.airw.id
  task_definition = aws_ecs_task_definition.airw_api.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = var.vpc_subnet_ids
    security_groups  = [aws_security_group.task.id]
    assign_public_ip = true
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.airw_api.arn
    container_name   = "airw-api"
    container_port   = 8000
  }

  depends_on = [
    aws_lb_listener.airw_api,
    aws_cloudwatch_log_group.airw_api,
  ]

  # Review item #11: Application Auto Scaling (below) owns the task count;
  # without this every full plan would put the service back to 1 task.
  lifecycle {
    ignore_changes = [desired_count]
  }
}

resource "aws_lb" "airw_api" {
  name               = "airw-api-alb"
  internal           = false
  load_balancer_type = "application"
  security_groups    = [aws_security_group.alb.id]
  subnets            = var.vpc_subnet_ids
}

resource "aws_lb_target_group" "airw_api" {
  name        = "airw-api-tg"
  port        = 8000
  protocol    = "HTTP"
  vpc_id      = var.vpc_id
  target_type = "ip"

  health_check {
    path                = "/health"
    healthy_threshold   = 2
    unhealthy_threshold = 3
    interval            = 30
  }
}

# Port 80. Without a domain (var.domain_name unset) it forwards to the app,
# exactly as before. With a domain, the ACM cert + 443 listener below are
# created and this listener only redirects (HTTP 301) to HTTPS.
resource "aws_lb_listener" "airw_api" {
  load_balancer_arn = aws_lb.airw_api.arn
  port              = 80
  protocol          = "HTTP"

  dynamic "default_action" {
    for_each = var.domain_name == "" ? [1] : []
    content {
      type             = "forward"
      target_group_arn = aws_lb_target_group.airw_api.arn
    }
  }

  dynamic "default_action" {
    for_each = var.domain_name != "" ? [1] : []
    content {
      type = "redirect"

      redirect {
        port        = "443"
        protocol    = "HTTPS"
        status_code = "HTTP_301"
      }
    }
  }
}

variable "vpc_id" {
  description = "REQUIRED before apply"
  type        = string
  default     = ""
}

# ---------------------------------------------------------------------------
# Security groups
#
# ALB: internet -> 80/443
# ECS: ALB -> 8000
# RDS: ECS -> 5432
# ---------------------------------------------------------------------------

resource "aws_security_group" "alb" {
  name        = "airw-alb-sg"
  description = "Allows inbound HTTP/HTTPS from the internet to the ALB"
  vpc_id      = var.vpc_id

  ingress {
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "task" {
  name        = "airw-task-sg"
  description = "Allows inbound 8000 from the ALB only"
  vpc_id      = var.vpc_id

  ingress {
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "db" {
  name        = "airw-db-sg"
  description = "Allows inbound 5432 from the ECS task only"
  vpc_id      = var.vpc_id

  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.task.id]
  }
}

# ---------------------------------------------------------------------------
# RDS Postgres + pgvector
# ---------------------------------------------------------------------------

variable "db_subnet_group_subnet_ids" {
  description = "REQUIRED before apply if using the RDS resource — typically your private subnets"
  type        = list(string)
  default     = []
}

resource "aws_db_subnet_group" "airw" {
  name       = "airw-db-subnets"
  subnet_ids = var.db_subnet_group_subnet_ids
}

resource "aws_db_instance" "airw_postgres" {
  identifier             = "airw-postgres"
  engine                 = "postgres"
  engine_version         = "16.15"
  instance_class         = "db.t4g.micro"
  allocated_storage      = 20
  db_name                = "airw"
  username               = "airw"
  password               = data.aws_secretsmanager_secret_version.rds_master_password.secret_string
  db_subnet_group_name   = aws_db_subnet_group.airw.name
  vpc_security_group_ids = [aws_security_group.db.id]
  publicly_accessible    = false
  # Review item #29. WARNING: enabling encryption on an existing instance
  # FORCES A REPLACEMENT (destroy + create) of airw-postgres. That is
  # acceptable only while it holds no real data — which is the case today
  # (every store still defaults to sqlite). A final snapshot is taken first.
  storage_encrypted         = true
  skip_final_snapshot       = false
  final_snapshot_identifier = "airw-postgres-final"

  # Review item #11: the password is set once at creation; a later change in
  # the secret (rotation) must not show up as plan drift.
  lifecycle {
    ignore_changes = [password]
  }
}

# ---------------------------------------------------------------------------
# Neo4j
# ---------------------------------------------------------------------------

# Neo4j is managed separately (Aura or self-hosted) and is not provisioned
# by this AWS provider configuration.

# ---------------------------------------------------------------------------
# HTTPS / ACM (optional — only created if var.domain_name is set)
# ---------------------------------------------------------------------------

variable "domain_name" {
  description = "Optional. If set, provisions an ACM cert + HTTPS listener for this domain (must be in a Route53 hosted zone you control)."
  type        = string
  default     = ""
}

variable "route53_zone_id" {
  description = "REQUIRED if domain_name is set"
  type        = string
  default     = ""
}

resource "aws_acm_certificate" "airw_api" {
  count             = var.domain_name != "" ? 1 : 0
  domain_name       = var.domain_name
  validation_method = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "airw_api_cert_validation" {
  for_each = var.domain_name != "" ? {
    for dvo in aws_acm_certificate.airw_api[0].domain_validation_options : dvo.domain_name => {
      name  = dvo.resource_record_name
      type  = dvo.resource_record_type
      value = dvo.resource_record_value
    }
  } : {}

  zone_id = var.route53_zone_id
  name    = each.value.name
  type    = each.value.type
  ttl     = 60
  records = [each.value.value]
}

resource "aws_acm_certificate_validation" "airw_api" {
  count                   = var.domain_name != "" ? 1 : 0
  certificate_arn         = aws_acm_certificate.airw_api[0].arn
  validation_record_fqdns = [for r in aws_route53_record.airw_api_cert_validation : r.fqdn]
}

resource "aws_lb_listener" "airw_api_https" {
  count             = var.domain_name != "" ? 1 : 0
  load_balancer_arn = aws_lb.airw_api.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = aws_acm_certificate_validation.airw_api[0].certificate_arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.airw_api.arn
  }
}

# ---------------------------------------------------------------------------
# Autoscaling
# ---------------------------------------------------------------------------

variable "min_capacity" {
  default = 1
}

variable "max_capacity" {
  default = 4
}

resource "aws_appautoscaling_target" "airw_api" {
  max_capacity       = var.max_capacity
  min_capacity       = var.min_capacity
  resource_id        = "service/${aws_ecs_cluster.airw.name}/${aws_ecs_service.airw_api.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}

resource "aws_appautoscaling_policy" "airw_api_cpu" {
  name               = "airw-api-cpu-target-tracking"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.airw_api.resource_id
  scalable_dimension = aws_appautoscaling_target.airw_api.scalable_dimension
  service_namespace  = aws_appautoscaling_target.airw_api.service_namespace

  target_tracking_scaling_policy_configuration {
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }

    target_value       = 60.0
    scale_in_cooldown  = 120
    scale_out_cooldown = 60
  }
}

# ---------------------------------------------------------------------------
# Alerting (review item #19): CloudWatch alarms + a monthly AWS Budget, all
# notifying one SNS topic with an email subscription. AWS sends a
# confirmation email after the first apply; nothing arrives until it is
# confirmed.
# ---------------------------------------------------------------------------

variable "alert_email" {
  description = "Email address subscribed to the alerts SNS topic (must confirm the subscription email)"
  type        = string
  # Personal data: kept out of plan output (CI plan logs are visible to repo readers).
  sensitive = true
}

variable "monthly_budget_usd" {
  description = "Monthly AWS cost budget in USD; alerts at 80% actual and 100% forecast"
  type        = number
  default     = 25
}

resource "aws_sns_topic" "alerts" {
  name = "airw-alerts"
}

data "aws_iam_policy_document" "alerts_topic" {
  statement {
    sid       = "AllowCloudWatchAndBudgetsToPublish"
    actions   = ["SNS:Publish"]
    resources = [aws_sns_topic.alerts.arn]
    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com", "budgets.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_sns_topic_policy" "alerts" {
  arn    = aws_sns_topic.alerts.arn
  policy = data.aws_iam_policy_document.alerts_topic.json
}

resource "aws_sns_topic_subscription" "alerts_email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# 5xx responses (from the ALB itself or the app) above 5% of requests for
# two 5-minute periods. No traffic counts as 0%. RequestCount only counts
# requests that reached a target, so the ALB's own 5xx (e.g. 503 with no
# healthy target) are added to the denominator: a total outage reads 100%.
resource "aws_cloudwatch_metric_alarm" "alb_5xx_rate" {
  alarm_name          = "airw-alb-5xx-rate"
  alarm_description   = "ALB 5xx responses above 5% of requests"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 5
  evaluation_periods  = 2
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  metric_query {
    id          = "rate"
    expression  = "MIN([100, IF(FILL(requests, 0) + FILL(elb5xx, 0) > 0, 100 * (FILL(elb5xx, 0) + FILL(target5xx, 0)) / (FILL(requests, 0) + FILL(elb5xx, 0)), 0)])"
    label       = "5xx percent"
    return_data = true
  }

  metric_query {
    id = "requests"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "RequestCount"
      dimensions  = { LoadBalancer = aws_lb.airw_api.arn_suffix }
      period      = 300
      stat        = "Sum"
    }
  }

  metric_query {
    id = "elb5xx"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_ELB_5XX_Count"
      dimensions  = { LoadBalancer = aws_lb.airw_api.arn_suffix }
      period      = 300
      stat        = "Sum"
    }
  }

  metric_query {
    id = "target5xx"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_Target_5XX_Count"
      dimensions  = { LoadBalancer = aws_lb.airw_api.arn_suffix }
      period      = 300
      stat        = "Sum"
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "alb_unhealthy_targets" {
  alarm_name          = "airw-alb-unhealthy-targets"
  alarm_description   = "At least one ALB target is failing /health"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "UnHealthyHostCount"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
  dimensions = {
    LoadBalancer = aws_lb.airw_api.arn_suffix
    TargetGroup  = aws_lb_target_group.airw_api.arn_suffix
  }
}

# Needs Container Insights on the cluster (RunningTaskCount and
# DesiredTaskCount are not published without it).
resource "aws_cloudwatch_metric_alarm" "ecs_running_below_desired" {
  alarm_name          = "airw-ecs-running-below-desired"
  alarm_description   = "Fewer ECS tasks running than desired for 10 minutes"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  evaluation_periods  = 2
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  metric_query {
    id          = "shortfall"
    expression  = "desired - running"
    label       = "Desired minus running tasks"
    return_data = true
  }

  metric_query {
    id = "running"
    metric {
      namespace   = "ECS/ContainerInsights"
      metric_name = "RunningTaskCount"
      dimensions = {
        ClusterName = aws_ecs_cluster.airw.name
        ServiceName = aws_ecs_service.airw_api.name
      }
      period = 300
      stat   = "Minimum"
    }
  }

  metric_query {
    id = "desired"
    metric {
      namespace   = "ECS/ContainerInsights"
      metric_name = "DesiredTaskCount"
      dimensions = {
        ClusterName = aws_ecs_cluster.airw.name
        ServiceName = aws_ecs_service.airw_api.name
      }
      period = 300
      stat   = "Maximum"
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_cpu_high" {
  alarm_name          = "airw-rds-cpu-high"
  alarm_description   = "RDS CPU above 80% for 15 minutes"
  namespace           = "AWS/RDS"
  metric_name         = "CPUUtilization"
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  threshold           = 80
  comparison_operator = "GreaterThanThreshold"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
  dimensions          = { DBInstanceIdentifier = aws_db_instance.airw_postgres.identifier }
}

resource "aws_cloudwatch_metric_alarm" "rds_free_storage_low" {
  alarm_name          = "airw-rds-free-storage-low"
  alarm_description   = "RDS free storage below 2 GiB"
  namespace           = "AWS/RDS"
  metric_name         = "FreeStorageSpace"
  statistic           = "Minimum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 2147483648
  comparison_operator = "LessThanThreshold"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
  dimensions          = { DBInstanceIdentifier = aws_db_instance.airw_postgres.identifier }
}

resource "aws_budgets_budget" "monthly" {
  name         = "airw-monthly-cost"
  budget_type  = "COST"
  time_unit    = "MONTHLY"
  limit_amount = var.monthly_budget_usd
  limit_unit   = "USD"

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 80
    threshold_type            = "PERCENTAGE"
    notification_type         = "ACTUAL"
    subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
  }

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 100
    threshold_type            = "PERCENTAGE"
    notification_type         = "FORECASTED"
    subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
  }

  depends_on = [aws_sns_topic_policy.alerts]
}

output "alb_dns_name" {
  description = "Hit http://<this>/health once applied"
  value       = aws_lb.airw_api.dns_name
}

output "rds_endpoint" {
  description = "RDS host; POSTGRES_DSN is built from it (airw/postgres-dsn secret)"
  value       = aws_db_instance.airw_postgres.address
}

# ---------------------------------------------------------------------------
# Remaining production hardening / follow-up work
#
# - Neo4j external management
# - HTTPS/ACM when a real domain is supplied
# ---------------------------------------------------------------------------