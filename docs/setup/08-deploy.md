# 8. Hosting: one server first, AWS later

## Stage 1: one VM (staging and the first production weeks)
A 4 vCPU / 8 GB VM (Hetzner, DigitalOcean, Lightsail; about $20 to $50 a month) runs the same compose stack.

```bash
# on the VM (Ubuntu 24.04)
curl -fsSL https://get.docker.com | sh
git clone <your repo> triage && cd triage
doppler setup --project triage --config prd
doppler run -- docker compose -f docker-compose.yml -f infra/vm/compose.override.yml --profile llm up -d
```
- `infra/vm/Caddyfile` gives HTTPS automatically and exposes only `/webhook/*`, `/webhook-waiting-slack` (n8n) and `/v1/webhooks/twilio` (service). The n8n editor, the console and the admin API stay private: reach them over Tailscale or Cloudflare Access.
- Firewall: allow 22 (from your IP or Tailscale only), 80 and 443.
- Backups: nightly `pg_dump` of the three databases to object storage, kept 30 days; test a restore once.
- Updates: pin `N8N_IMAGE` and `LITELLM_IMAGE` to versions; update monthly on staging first.
- Monitoring: an uptime check on `/healthz`; workflow 05 posts errors to `#triage-ops`.

## Stage 2: AWS (when volume or compliance calls for it)
`infra/aws/` sketches: ECS Fargate for the service, n8n main and workers, and LiteLLM; RDS Postgres; ElastiCache Redis; Secrets Manager; an ALB that forwards only the webhook paths; everything else private behind VPN or SSO. Roughly $250 to $450 a month at low volume. Read `infra/aws/README.md` before applying.

## Environments
| | Local | Staging | Production |
|---|---|---|---|
| Salesforce | Developer Edition | Second Developer Edition or a sandbox | Company org |
| Jira | SUP on your Free site | Separate project `SUPTEST` | SUP |
| Slack | Your workspace, test channels | Same workspace, `-staging` channels | Real channels |
| Models | Keyword model or dev keys | Staging keys | Production keys, zero retention |
| Phase | any | gated | shadow -> gated -> assisted |

## Go-live checklist
- [ ] All end-to-end tests in 06-n8n.md pass on staging
- [ ] `APP_ENV=production`, real model, keyword model refused
- [ ] Approvers named and in `APPROVER_SLACK_IDS`; weekend rota agreed
- [ ] Provider data agreements signed; retention settings checked
- [ ] Backups run and one restore tested
- [ ] Phase `shadow` for days 1 to 3, then `gated`
