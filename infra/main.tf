# PHASE 4 SCAFFOLD — NOT YET APPLIED OR VALIDATED.
#
# This is a starting skeleton for deploying the containerized app to
# AWS ECS Fargate, matching the target architecture's Docker/AWS/ECS
# deployment goal. It has not been run against a real AWS account from
# this environment (no AWS credentials/reachable endpoints in the build
# sandbox). Treat every resource below as a draft to review, fill in
# (VPC/subnet ids, ECR repo, secrets), and `terraform plan` yourself
# before `apply`.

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

resource "aws_ecs_cluster" "airw" {
  name = "airw-cluster"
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

resource "aws_iam_role_policy" "airw_bedrock_invoke" {
  name = "airw-bedrock-invoke"
  role = aws_iam_role.airw_task_role.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
      Resource = "arn:aws:bedrock:${var.aws_region}::foundation-model/anthropic.*"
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
      Resource = [aws_secretsmanager_secret.anthropic_api_key.arn]
    }]
  })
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
        { name = "GRAPH_STORE_BACKEND", value = "neo4j" },
        { name = "LLM_BACKEND", value = var.llm_backend },
        { name = "POSTGRES_DSN", value = var.postgres_dsn },
      ]
      secrets = [
        { name = "ANTHROPIC_API_KEY", valueFrom = aws_secretsmanager_secret.anthropic_api_key.arn }
      ]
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

variable "llm_backend" {
  default = "anthropic" # set to "bedrock" to use the BedrockLLM adapter instead of direct Anthropic API
}

variable "postgres_dsn" {
  description = "Only used when vector_store_backend/memory_store_backend = pgvector/postgres"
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

  depends_on = [aws_lb_listener.airw_api]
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

resource "aws_lb_listener" "airw_api" {
  load_balancer_arn = aws_lb.airw_api.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.airw_api.arn
  }
}

variable "vpc_id" {
  description = "REQUIRED before apply"
  type        = string
  default     = ""
}

# ---------------------------------------------------------------------------
# Security groups (Phase 6 fix)
#
# An earlier draft of this file pointed the ALB, the ECS task, AND the RDS
# instance at the same var.vpc_security_group_id. That doesn't actually
# work as real infrastructure: the ALB needs inbound 80/443 open to the
# internet, the ECS task should only accept 8000 from the ALB (not from
# the internet directly), and RDS should only accept 5432 from the ECS
# task. Reusing one group for all three either over-exposes the task/DB
# to the internet or under-permits the ALB->task->DB chain, depending on
# how you'd filled in the shared group's rules. Split into three,
# self-referencing where it matters.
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
    cidr_blocks = ["0.0.0.0/0"] # needed for api.anthropic.com / api.github.com / etc. egress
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
# RDS Postgres + pgvector (Phase 5 addition)
#
# Verified against AWS's own release notes (aws.amazon.com/about-aws/
# whats-new/2024/11/amazon-rds-for-postgresql-pgvector-080, checked
# 2026-08-25): pgvector 0.8.0+ requires PostgreSQL 16.5 or higher on RDS
# (16.4 does NOT qualify — an earlier draft of this file had 16.4, which
# would have silently landed on an older pgvector; fixed to 16.8 below
# for margin above the 16.5 floor). Still draft/unapplied: needs real
# subnet/security-group values and hasn't been run against an account.
# `CREATE EXTENSION vector;` still needs to be run once against the
# resulting DB — RDS provisions the instance, not the extension.
# ---------------------------------------------------------------------------

variable "db_subnet_group_subnet_ids" {
  description = "REQUIRED before apply if using the RDS resource — typically your private subnets"
  type        = list(string)
  default     = []
}

variable "rds_master_password" {
  description = "REQUIRED before apply if using the RDS resource — pass via TF_VAR or a secrets backend, never commit a real value"
  type        = string
  sensitive   = true
  default     = ""
}

resource "aws_db_subnet_group" "airw" {
  name       = "airw-db-subnets"
  subnet_ids = var.db_subnet_group_subnet_ids
}

resource "aws_db_instance" "airw_postgres" {
  identifier                = "airw-postgres"
  engine                    = "postgres"
  engine_version            = "16.8"         # >= 16.5 required for pgvector 0.8.0+ on RDS — see note above
  instance_class            = "db.t4g.micro" # right-size for real load before going to production
  allocated_storage         = 20
  db_name                   = "airw"
  username                  = "airw"
  password                  = var.rds_master_password
  db_subnet_group_name      = aws_db_subnet_group.airw.name
  vpc_security_group_ids    = [aws_security_group.db.id]
  publicly_accessible       = false
  skip_final_snapshot       = false
  final_snapshot_identifier = "airw-postgres-final"
}

# Build POSTGRES_DSN for the task definition from the RDS output instead
# of the placeholder var.postgres_dsn, once this resource is in use:
#   postgres_dsn = "postgresql://airw:${var.rds_master_password}@${aws_db_instance.airw_postgres.address}:5432/airw"

# ---------------------------------------------------------------------------
# Neo4j (Phase 5 note, not a resource)
#
# Neo4j has no first-class AWS Terraform resource — it's either (a) Neo4j
# Aura, a managed SaaS provisioned via Neo4j's own console/API (out of
# scope for the `aws` provider; use the `neo4j` Aura API or their
# Terraform provider — https://neo4j.com/docs/aura/platform/api/
# — separately), or (b) self-hosted on an EC2 instance (a much bigger
# resource than fits this draft — networking, EBS-backed data volume,
# systemd unit, and the JVM heap sizing that Neo4j actually needs to run
# well). Neither is included here because both need account-specific
# decisions (Aura org/project, or EC2 instance sizing) this sandbox can't
# make for you. Point NEO4J_URI/NEO4J_PASSWORD at whichever you choose.
# ---------------------------------------------------------------------------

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
# Autoscaling (Phase 5 addition) — target-tracking on ECS service CPU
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

output "alb_dns_name" {
  description = "Hit http://<this>/health once applied"
  value       = aws_lb.airw_api.dns_name
}

output "rds_endpoint" {
  description = "Use with rds_master_password to build POSTGRES_DSN, or run CREATE EXTENSION vector via psql"
  value       = aws_db_instance.airw_postgres.address
}

# ---------------------------------------------------------------------------
# STILL NOT DONE (needs account-specific decisions this sandbox can't make,
# and — for terraform init/plan/apply specifically — needs
# registry.terraform.io reachability this sandbox's egress list also
# doesn't allow, so none of this file has been run through even
# `terraform validate`, only syntax-checked with python-hcl2; see README):
#   - Remote state backend (S3 + DynamoDB lock table) — see
#     infra/backend.tf.example; not inlined here because a `backend {}`
#     block can't be conditional and shouldn't silently assume a bucket
#     exists.
#   - `terraform plan`/`apply` executed against a real AWS account.
# ---------------------------------------------------------------------------
