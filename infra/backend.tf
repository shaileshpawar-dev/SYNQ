# Remote state (review item #10). The bucket and lock table are created by
# the separate infra/bootstrap stack. Backend blocks can't use variables,
# so these names are literal and must match infra/bootstrap/main.tf
# (tests/test_infra_backend.py checks it).
#
# One-time migration from the old local state, after the bootstrap apply:
#   cd infra && terraform init -migrate-state
# See README "Remote Terraform state".
terraform {
  backend "s3" {
    bucket         = "synq-tfstate-aps1-33e44193"
    key            = "synq/terraform.tfstate"
    region         = "ap-south-1"
    dynamodb_table = "synq-terraform-locks"
    encrypt        = true
  }
}
