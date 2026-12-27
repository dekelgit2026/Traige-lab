# Skeleton for the AWS production layout. Fill in VPC/subnet ids and images.
# terraform init && terraform plan -var env=staging
terraform {
  required_providers { aws = { source = "hashicorp/aws", version = "~> 5.0" } }
  backend "s3" {}   # state in S3 + DynamoDB lock, configured per environment
}
provider "aws" { region = var.region }

variable "region" { default = "eu-central-1" }
variable "env"    { type = string }

locals { name = "triage-${var.env}" }

# --- secrets: one KMS key, one secret per item, read only by the task role that needs it
resource "aws_kms_key" "triage" {
  description         = "${local.name} secrets"
  enable_key_rotation = true
}
resource "aws_secretsmanager_secret" "s" {
  for_each   = toset(["anthropic_api_key", "openai_api_key", "gemini_api_key", "litellm_master_key",
                      "litellm_vk_triage", "litellm_vk_eval", "n8n_encryption_key", "triage_service_token",
                      "triage_admin_token", "n8n_webhook_token", "pii_hmac_key", "slack_bot_token", "slack_signing_secret",
                      "jira_api_token", "salesforce_client_secret", "pagerduty_routing_key", "twilio_auth_token"])
  name       = "/triage/${var.env}/${each.key}"
  kms_key_id = aws_kms_key.triage.arn
}

# --- data
# aws_db_instance "pg"        : RDS Postgres 16, Multi-AZ in prod, encrypted, pgvector extension
# aws_elasticache_cluster     : Redis for the n8n queue
# --- compute (ECS Fargate)
# aws_ecs_cluster "triage"
# services: n8n-main (1), n8n-worker (2..N autoscale on queue depth), n8n-webhook (2),
#           triage-service (2, private), litellm (2, private), mock-systems (staging only)
# Only LiteLLM's task role may read anthropic/openai/gemini keys.
# --- edge
# ALB with AWS WAF (rate limit, IP allow-list for /webhook/slack-*, Twilio IP ranges for /webhook/whatsapp-*)
# Only n8n webhook paths are public; n8n editor behind SSO / VPN.
# --- observability
# CloudWatch logs (30-day retention, no message bodies), alarms: error rate, P1 approval wait > 15 min,
# LLM spend per day, eval gate failures.
