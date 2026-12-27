# 1. Local stack (no keys, no accounts)

Goal: the service, n8n and Postgres running on your laptop, tests green, the console open.

## Install once
| Tool | Why | Check |
|---|---|---|
| Docker Desktop (or OrbStack on Mac) | Runs Postgres, Redis, n8n, the service, LiteLLM | `docker compose version` |
| Python 3.12 | Tests, eval, generators | `python3 --version` |
| Git | Version control | `git --version` |
| cloudflared (or ngrok) | A public HTTPS address so Slack can reach n8n | `cloudflared --version` |
| Doppler CLI or 1Password CLI (recommended) | Secrets without a `.env` file | `doppler --version` / `op --version` |

Salesforce, Slack and Jira are web apps: nothing to install for them. The Salesforce CLI (`sf`) is optional and only used by `scripts/sync_accounts_from_salesforce.py`.

## Steps
```bash
unzip triage-system.zip && cd triage-system
git init && git add . && git commit -m "Build pack from prototype"

python3 -m venv .venv && source .venv/bin/activate
pip install -r services/triage/requirements.txt
python -m pytest -q tests                  # every test should pass
python eval/run_eval.py                    # keyword baseline; report in eval/results/

python scripts/make_env.py                 # writes .env with fresh random passwords
# Leave the LLM keys empty for now; PRIMARY_PROVIDER=mock

docker compose up -d                       # postgres, redis, n8n, n8n-worker, triage
docker compose ps                          # all "healthy" or "running"
curl -s localhost:8080/healthz             # {"ok": true, ...}
```

Open:
- n8n: http://localhost:5678 (create the owner account on first visit)
- Console: http://localhost:8080/console (or open `gui/index.html` directly for the mock version)

## Try one message without n8n
```bash
curl -s -X POST localhost:8080/v1/intake \
  -H "Authorization: Bearer $TRIAGE_SERVICE_TOKEN" -H 'Content-Type: application/json' \
  -d '{"channel":"email","source_id":"test-1","sender":"ops@northwind.example",
       "auth_results":"dmarc=pass","subject":"Checkout down",
       "text":"Production is down for all users since 9am, checkout returns 500."}' | python -m json.tool
```
Expect category `bug`, priority `P1`, status `shadow` (nothing is queued to run in the shadow phase).

## Public address for Slack (step 3 onwards)
```bash
cloudflared tunnel --url http://localhost:5678
```
Put the printed `https://....trycloudflare.com/` in `.env` as `PUBLIC_WEBHOOK_URL` and run `docker compose up -d n8n n8n-worker`. Quick tunnels change address on every start; for a stable one, create a named Cloudflare tunnel (free) on a domain you own.

## Troubleshooting
- **Port in use:** change the left side of the port in `docker-compose.yml`.
- **Service exits at start:** `docker compose logs triage`. A duplicate domain in `data/accounts.json` stops it on purpose.
- **Reset everything:** `docker compose down -v` deletes the databases.
