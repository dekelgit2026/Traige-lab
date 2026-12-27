# Data model

Source: `services/triage/app/store.py` (SQLAlchemy) and `infra/sql/02_schema.sql.tpl` (Postgres, with roles).

## Tables

**requests** — one per inbound message
| Column | Notes |
|---|---|
| `id` | `req_` + hash of `source_key` (stable across retries) |
| `source_key` | `channel:source_id`, unique: Gmail message id, Slack `channel:ts`, Twilio MessageSid |
| `thread_key` | `gmail:<threadId>`, `slack:<channel>:<thread_ts>`, `wa:<phone>`; links follow-ups |
| `channel`, `sender`, `sender_verified` | Verified = DMARC pass, Slack profile email of a customer domain, or a valid Twilio signature |
| `account_id`, `category`, `priority` | Final values (after approver edits) |
| `status` | `shadow`, `pending_approval`, `in_progress`, `done`, `needs_attention`, `rejected` |
| `approval_due_at` | received + `sla_hours.approval` (P1: 15 min, others 4 h) |
| `claimed_by`, `claimed_at` | Console claim; expires after 15 minutes |
| `follow_up_of` | Request id of the earlier message in the thread |
| `record` | The pipeline output (redacted text, verdict, decision, model, sender check) as JSON |

**actions** — every planned action
| Column | Notes |
|---|---|
| `id` | Idempotency key: hash of request id, action type and position. Same on every retry. |
| `type` | `jira.create_issue`, `jira.add_comment`, `salesforce.create_task`, `salesforce.create_case`, `salesforce.add_note`, `slack.post`, `slack.dm`, `pagerduty.trigger`, `customer.ack`, `human_review` |
| `risk` | `internal`, `external`, `customer_ack`, `review` |
| `status` | `awaiting_approval`, `blocked` (waits for `after_id`), `ready`, `held` (kill switch), `running` (leased), `done`, `failed`, `cancelled`, `skipped` |
| `after_id` | Runs only after this action is done (e.g. the Slack notice after the Jira issue exists) |
| `attempts`, `lease_until`, `external_id`, `error`, `payload` | |

**approvals** — who decided what (append-only for the app role): `request_id`, `approver` (Slack id), `outcome` (`approved`, `edited_and_approved`, `rejected`), `reason`, `edits`, `decided_at`.

**settings** — runtime switches: `phase`, `writes_enabled`. Changed only through the admin API; every change is in `audit_log`.

**audit_log** — append-only: intake, decisions, claims, action results, setting changes, personal-data views.

**pii_tokens** — redaction token -> original value, 30-day expiry. In production encrypt `value` with pgcrypto using a key from the secrets manager (backlog item).

## Account facts
Local: `data/accounts.json`. Production: a nightly copy of these Salesforce fields:

| Field | Salesforce |
|---|---|
| id, name, domain | `Account.Id`, `Name`, `Website` (domain) |
| tier, vip, icp, arr_usd | `Tier__c`, `VIP__c`, `ICP__c`, `ARR__c` |
| csm, csm_sf_user_id, csm_slack | `CSM__c` -> User `Name`, `Id`, `Slack_User_Id__c` |
| supervisor, supervisor_sf_user_id, supervisor_slack | `Account_Supervisor__c` -> same |
| renewal_date | Next open Opportunity with `Type = 'Renewal'`, `CloseDate` |
| slack_channel | `Support_Slack_Channel__c` (only for per-customer channels) |
| whatsapp_contacts | `Contact.MobilePhone` on managed accounts |

Two accounts with the same domain or Slack channel stop the service at start-up: fix the CRM data rather than guess.
