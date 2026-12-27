# Secrets

**Rule:** raw provider keys live in one place (the LiteLLM gateway's environment,
filled from a secrets manager). Everything else gets a narrower key that can be
revoked on its own.

## Where each secret lives

| Secret | Held by | Used for | Rotate |
|---|---|---|---|
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` | LiteLLM only | Model calls | 90 days, or at once if leaked |
| `LITELLM_MASTER_KEY` | Admin only (not in any service) | Minting and revoking virtual keys | 90 days |
| `LITELLM_VIRTUAL_KEY` (triage-service) | Triage service | Classification. $50 / 30 days, 120 requests/min, model allow-list | 90 days |
| `LITELLM_EVAL_KEY` (eval-runner) | Eval runner / CI | Cross-model eval. $30 / 30 days, 60/min | 90 days |
| `TRIAGE_SERVICE_TOKEN` | n8n credential "Triage service token" | n8n -> service calls | 90 days |
| `TRIAGE_ADMIN_TOKEN` | Named admins | Phase changes, stop writes | 90 days |
| `N8N_WEBHOOK_TOKEN` | Service and n8n credential "n8n webhook token" | Service -> n8n approval webhook | 90 days |
| `PII_HMAC_KEY` | Service | Redaction tokens | Yearly (old tokens stop matching) |
| `N8N_ENCRYPTION_KEY` | n8n | Encrypts n8n's stored credentials | Never casually: losing it loses every n8n credential |
| Slack bot token + signing secret | n8n credential "Slack triage bot" | Slack read, post, DM, approvals | When staff with access leave |
| Jira API token (`triage-bot` user) | n8n credential "Jira triage-bot" | Create issues and comments | 90 days (Atlassian tokens can expire; set a calendar reminder) |
| Salesforce Connected App client id/secret | n8n credential "Salesforce triage integration" | Integration user OAuth | 180 days |
| Twilio auth token | Service (signature check) and n8n credential "Twilio account" | WhatsApp | 90 days |
| PagerDuty routing key | n8n credential "PagerDuty routing key" | Pages | Yearly |
| Database passwords | Compose / secrets manager | One role per component | 180 days |

## How to store them

| Stage | Store | How it reaches the containers |
|---|---|---|
| Local | 1Password vault "triage-dev" or Doppler project `triage` / config `dev` | `doppler run -- docker compose up -d` or `op run --env-file=.env.tpl -- docker compose up -d`. A plain `.env` works but is the weakest option; it is git-ignored. |
| Staging / VM | Doppler config `stg` (or 1Password service account) | Same `run` wrapper on the VM; no `.env` on disk |
| AWS | Secrets Manager (`infra/aws/main.tf` creates the entries) | ECS task definitions reference each secret by ARN; the task role can read only its own |

n8n credentials are entered once in the n8n UI (encrypted with `N8N_ENCRYPTION_KEY`) and never placed in workflow JSON. Code nodes cannot read environment variables (`N8N_BLOCK_ENV_ACCESS_IN_NODE=true`).

## The three-provider eval
1. Put the three provider keys in the store; only LiteLLM reads them.
2. `docker compose --profile llm up -d` starts the gateway.
3. `scripts/mint_virtual_keys.sh` prints the two virtual keys; store them.
4. `python eval/run_eval.py --providers anthropic,openai,gemini,anthropic-fast,openai-fast,gemini-fast` runs every case through each model with the eval key; `--judge` adds cross-grading (each model rates the others' summaries).
5. The gateway's spend log shows cost per model; the budget stops a runaway loop.

## Provider account settings (before real customer text)
- Turn on zero data retention or the strictest retention offered for API traffic on each account (or confirm in the contract), and confirm the API terms say inputs are not used for training.
- Sign each provider's data processing agreement.
- Separate keys per environment (dev, staging, prod) so a leaked dev key never reaches production data.

## If a key leaks
1. Revoke it at the provider (or `/key/delete` for a virtual key).
2. Put the new value in the store; restart the one container that uses it.
3. Check the gateway spend log and provider usage for the window; record it in the audit log.
