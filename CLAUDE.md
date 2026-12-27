# CLAUDE.md

Guidance for Claude Code working in this repository.

## What this is
An AI triage system for B2B customer requests (email, Slack, WhatsApp). The model
only classifies; deterministic, tested code decides priority, routing and which
actions need a human. Start with README.md, then docs/specs/architecture.md.

## Non-negotiable rules
1. **The model never acts.** It returns a JSON verdict (`providers.VERDICT_SCHEMA`). Only `policy.py` decides; only n8n writes to external systems, using action ids from the service.
2. **Every action is idempotent.** Use the action `id` as the key in the target system (Jira label `tri-<id>`, Salesforce `Triage_Key__c`, PagerDuty `dedup_key`). Never create a record without checking for that key.
3. **Nothing external runs without approval in shadow and gated phases.** Do not weaken `always_hitl` in `config/policy.yaml` without a decision recorded in docs/specs/decisions.md.
4. **No raw personal data to models, logs, Slack cards or n8n execution data.** Redact with `guardrails.scan` first. Escape customer text with `guardrails.slack_safe` before it goes into Slack.
5. **Sender identity gates tier priority.** Unverified senders never get a VIP/ICP override.
6. **No secrets in code, workflow JSON, tests or docs.** Keys live in the secrets manager; only LiteLLM sees provider keys.
7. **Tests stay at 100%.** `python -m pytest -q tests` must pass before every commit. Add a test for every rule you add, including a negative test for every new guardrail pattern.

8. **Churn risk is code, never a model.** `ticketsrc/analytics.py` scores it from rules; an LLM may only group tickets (the `labeler` hook). Every flag carries its reasons.
9. **MCP servers stay read-only.** Every tool in `ticketsrc/mcp_server.py` is marked read-only and treats ticket text as data. Writes go through n8n with approvals, never through MCP.

## Commands
```bash
pip install -r services/triage/requirements.txt
python -m pytest -q tests
python eval/run_eval.py                         # baseline; add --providers cascade with keys
python scripts/build_n8n_workflows.py           # never hand-edit n8n/workflows/*.json
python scripts/build_console.py
python scripts/build_account_dashboard.py       # edit gui/*_template.html, never the built pages
docker compose up -d
```

## Where things live
- Rules: `config/policy.yaml` (one place; code reads it).
- Message flow: `pipeline.run` (pure: no database, no network except the model call).
- State machine: `store.py` — request `pending_approval -> in_progress -> done | needs_attention | rejected | shadow`; action `awaiting_approval | blocked | ready | held -> running -> done | failed | cancelled | skipped`.
- API: `main.py`. n8n is the only caller with `TRIAGE_SERVICE_TOKEN`; admin settings need `TRIAGE_ADMIN_TOKEN`.
- Workflows: `scripts/build_n8n_workflows.py` generates `n8n/workflows/`.
- Unified tickets: `services/sources/ticketsrc/` (spec: docs/specs/unified-tickets.md). Adding a live source means a new adapter returning unified dicts; views, MCP tools and the policy hook stay the same. The triage service attaches each account's health at start-up (`main.attach_account_health`); `policy.decide` reads `account["health"]`.

- Suggested actions: `ticketsrc/insights.py` (rules only, read-only). Feeds the dashboard's Actions tab, `GET /v1/insights`, the ask bot and workflow 08.

## Conventions
- Python 3.12, type hints, small pure functions; SQLAlchemy Core (SQLite in tests, Postgres in production).
- New category or action type: add it to `providers.CATEGORIES` or `policy.action_classes`, `policy.plan_actions`, the n8n `Prepare call` code and `By target` switch, `tests/test_policy.py`, and a test-set case.
- Model ids and prices are in `providers.PRICES` / `DEFAULT_MODELS` and `config/litellm.config.yaml`; check each provider's pricing page before changing them.
- Prompt changes: run `python eval/run_eval.py --providers cascade` before and after; paste both summaries in the PR.

## Build backlog (in order)

See docs/build-plan.md. Next items: real Slack/Jira/Salesforce ids in `data/accounts.json` (or the Salesforce sync), the approver console against the real API (docs/specs/console.md), encrypting `pii_tokens.value` with pgcrypto, Presidio in the container, the real `test` split from 400 redacted past messages.
