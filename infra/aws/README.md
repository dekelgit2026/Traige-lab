# AWS deployment (stage 2)
- **Edge:** ALB + WAF. Public paths only: n8n `/webhook/*`, `/webhook-waiting/*`, `/webhook-waiting-slack`, the OAuth callback, and the service's `/v1/webhooks/twilio`. The n8n editor, console and admin API behind SSO or VPN.
- **Compute:** ECS Fargate in private subnets: n8n in queue mode (main, webhook, workers), the triage service, LiteLLM.
- **Data:** RDS Postgres 16 (requests, actions, approvals, audit, encrypted personal-data tokens), ElastiCache Redis for the n8n queue.
- **Secrets:** Secrets Manager + KMS; one IAM role per task, each reading only its own secrets; only LiteLLM reads provider keys.
- **SaaS:** Salesforce, Jira, Slack, Twilio, PagerDuty stay SaaS and reach only the public webhook paths.
- **Environments:** dev (laptop), staging (Salesforce sandbox, Jira `SUPTEST`, `-staging` Slack channels), prod.
- **Release:** GitHub Actions builds images, runs the tests and the eval gate, deploys to staging, then prod on manual approval.
- **Cost:** about $250 to $450 a month at low volume (Fargate tasks, small Multi-AZ RDS, Redis, ALB, NAT).

`main.tf` is a sketch (resource outline with comments), not a finished module: fill in networking and task definitions before `terraform apply`.
Alternative: GCP Cloud Run + Cloud SQL + Secret Manager works equally well; use the cloud your company already uses.
