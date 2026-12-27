# Build plan

The pack is a working skeleton: the service, policy, guardrails, state machine, five
n8n workflows, tests, eval harness and console prototype exist and pass their tests.
What remains is connecting real systems, real data, the production console and the
launch gates. Estimates are from the design review of Dec 22, 2026.

## Timeline (two engineers from Mon Jan 4, 2027)

| Weeks | Dates | Work | Done when |
|---|---|---|---|
| 1 | Jan 4-8 | Setup guides 01 to 06; real ids in Salesforce and Slack; provider keys and the first three-model run; legal requests (DPAs) sent | End-to-end tests 1 to 10 in 06-n8n.md pass on your free tiers |
| 2-3 | Jan 11-22 | Harden: Postgres in compose for tests, pgcrypto on `pii_tokens`, Presidio in the container, attachments stored and linked, Salesforce nightly sync, retry and alert tuning | All 12 end-to-end tests pass; restore from backup tested |
| 3-5 | Jan 18-Feb 5 | Real data: export about 500 past messages, redact, double-label; nightly eval; prompt work on the 100-case dev split only | Labels agreed; held-out split of 400 in place |
| 4-7 | Jan 25-Feb 19 | Approver console against the real API with SSO; admin view; staging VM | Approvers can work a full day from the console |
| 7 | Feb 15-19 | Gate review: eval gates on the held-out split, security review, DPAs signed, runbook, out-of-hours rota | Named owner signs off |
| 8 | Feb 22 | Production in **shadow** (days 1-3), then **gated** for two weeks | No unexplained differences between system and approvers |
| 11 | Mar 15 | **Assisted** for renewals and bugs that meet the gates; WhatsApp voice behind the same approvals | Gate held for two weeks of real traffic |

A lean version (n8n only, Slack as the only approval screen, no custom console, one engineer) reaches the gated phase around Feb 15.

## Cost

| Item | Recommended (12 weeks) | Lean (8 weeks) |
|---|---|---|
| People (at assumed rates: $150/h engineering, $100/h operations) | about $195k for about 35 person-weeks | about $70k to $90k |
| Eval stand-up (labelling and harness) | about $10k to $13k (included above) | about $5k |
| Running cost per year without Workato | about $10k to $20k (hosting, models, n8n Business if wanted) | same |
| Models | about $70 to $2,000 a year for 3,000 to 30,000 messages a month | same |

The pack removes some of weeks 1 to 2 (the critical fixes are done), but the dates
are set by accounts, legal, labelling and the gate, so they stand. With internal
staff the cash cost is lower and the time is the same.

## Backlog for Claude Code (in order)
1. Fill real ids: Slack channels and members, Salesforce users; run `scripts/sync_accounts_from_salesforce.py`.
2. Tests against Postgres (testcontainers) in CI as well as SQLite.
3. Encrypt `pii_tokens.value` with pgcrypto; key from the secrets manager.
4. Presidio in the service image for names and addresses; tests for false positives.
5. Attachments: store in object storage, link from Jira and Salesforce, never send to the model.
6. Console on the real API: `GET /v1/requests`, decisions, claim, admin settings; Slack or Google SSO.
7. Gmail `In-Reply-To` matching in addition to thread id.
8. Nightly eval job with `--gate`; post the summary in `#triage-ops`.
9. Metrics: approval time by priority, edit rate, override rate, cost per message (Grafana or a console view).
10. WhatsApp sender registration and template for out-of-window replies.
11. Unified tickets: nightly health refresh; churn reasons on the Slack approval card; Account 360 view in the console (start from `gui/accounts.html`).
12. Live read-only adapters for Salesforce Cases and Jira issues, then the helpdesk; keep the MCP tools unchanged.

## Lab exercise

