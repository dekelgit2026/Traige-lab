# Architecture

**Principle:** the model classifies; code decides; a person approves external
writes during launch; n8n does the writing with idempotency keys from the service.

## Components and who owns what

| Component | Owns | Does not do |
|---|---|---|
| **n8n** (self-hosted, queue mode) | Triggers (Gmail poll, Slack events), Slack approval cards, executing every write (Jira, Salesforce, Slack, PagerDuty, Gmail reply, Twilio), schedules (lease every minute, escalations every 5 min), error alerts | Decisions, state, classification |
| **Triage service** (Python, FastAPI) | Sender verification, redaction, the model call, the policy, the state of every request and action, approvals, escalation due times, kill switch, Twilio webhook | Writing to external systems |
| **LiteLLM gateway** | The only holder of provider keys; one OpenAI-compatible endpoint for Claude, OpenAI and Gemini; budgets, rate limits, retries | Business logic |
| **Postgres** | `requests`, `actions`, `approvals`, `settings`, `audit_log`, `pii_tokens`; n8n and LiteLLM databases (separate roles) | |
| **Slack** | Intake channel, approval cards, notices and DMs | Customer-facing chat on the free plan (see free-tier-limits.md) |
| **Salesforce** | Source of truth for accounts (tier, VIP, ICP, ARR, CSM, supervisor, renewal); receives Tasks and Cases | |
| **Jira** | Bug and idea tickets in SUP with P1 to P4 | |
| **LangChain** | Eval harness and cross-model judging | The production hot path (one structured call needs no framework) |
| **Workato** | Optional later (decision D1): governed writes if IT wants a second owner | Default path |

## One message, end to end

1. **Intake (n8n 01).** Gmail trigger (query excludes `label:ai-triaged`, read or unread) or Slack event. n8n normalizes it, adds the DMARC header (email) or the poster's profile email (Slack), and calls `POST /v1/intake` with a `source_id`.
2. **Idempotent intake (service).** `source_key = channel:source_id` is unique. A repeat returns the existing request: no new work. A message in a known thread (Gmail thread id, Slack thread, WhatsApp number within 14 days) becomes a follow-up: it plans a Jira comment or Salesforce note, not a new ticket.
3. **Pipeline (service).** Resolve the account (email domain, Slack profile email, phone) -> verify the sender -> redact personal data -> classify (cascade: fast model, strong model when unsure, sensitive or a bug) -> policy.
4. **Policy (service).** Final priority (severity from the model, tier rule in code), every action for every intent, each with an `id` (idempotency key), a risk class (internal, external, customer_ack), dependencies (`after`), and the reasons a person must approve.
5. **State (service).** Saved in one transaction with an audit entry. Internal actions (notices, real-P1 pages, the fixed acknowledgement) are `ready`; external writes are `awaiting_approval` unless the phase and the checks allow them to run alone.
6. **Approval (n8n 02 or the console).** Slack card in `#triage-approvals` listing every action; only listed approvers can press. The service checks the approver again, records the approval, then releases the actions. Edits (category, priority, owner) need a reason and re-plan the actions.
7. **Execution (n8n 03).** Every minute (and right after an approval), n8n leases up to 20 ready actions (10-minute lease), checks the target for the idempotency key, creates the record if absent, and reports `done` with the external id or `failed` with the error. Three failures -> `failed` -> escalation.
8. **Escalation (n8n 04).** Every 5 minutes: approvals past due (P1: 15 min) get a Slack reminder; P1 at 30 min pages the approver on call; failed actions are posted for a person.
9. **Errors (n8n 05).** Any workflow error posts to `#triage-ops`. Intake retries 3 times; a message that still fails stays unlabelled in Gmail and is picked up on the next poll.

## Why the service holds state (and not n8n)
Waiting n8n executions are not a database: they expire, they are hard to query,
and they hold customer text. With state in Postgres, a timeout is a query, a
replay is a status change, the console reads the same truth as Slack, and the kill
switch is a row in `settings`.

## Failure modes

| What fails | What happens |
|---|---|
| Model or gateway down | Intake returns 503; n8n retries 3x then alerts; Gmail message stays unlabelled and is retried next poll. No fallback to the keyword model in production. |
| Jira, Salesforce or Slack API error | Action returns to `ready` (up to 3 attempts), then `failed` + Slack alert. Dependents (the notice announcing the ticket) are cancelled. |
| n8n dies mid-action | Lease expires after 10 minutes; the action is retried; the idempotency check prevents a duplicate. |
| Approver doesn't answer | Reminder at the due time; P1 pages at 30 minutes; the card stays valid for 24 hours. |
| Something looks wrong | Admin sets "stop all writes": every external action is held; reading and logging continue. |

## Environments
- **Local:** docker compose, keyword model or real models through LiteLLM, free-tier Slack/Jira/Salesforce dev org.
- **Staging:** one VM (infra/vm), Salesforce sandbox or second dev org, separate Jira project, separate Slack workspace.
- **Production:** VM for the first weeks, then AWS (infra/aws). Only webhook paths are public; n8n editor, console and admin API behind VPN or SSO.
