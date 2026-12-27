# Guardrails, permissions and human approval

## Layers
1. **Sender verification** (`pipeline.sender_verified`): email needs `dmarc=pass` in Authentication-Results; Slack needs the poster's profile email on a customer domain (staff relaying a customer are marked unverified); WhatsApp needs a valid `X-Twilio-Signature`, checked in the service. Unverified senders never get tier priority and always need approval.
2. **Personal data** (`guardrails.redact`): API keys (OpenAI, Anthropic, Stripe, Slack, GitHub, Google), AWS keys, JWTs, passwords, IBANs, Luhn-checked cards, SSNs, emails (except the sender's own), IPv4 addresses, phone numbers. Tokens are HMAC-SHA256 with `PII_HMAC_KEY`. Optional Presidio pass for names and locations. Every pattern has positive and negative tests.
3. **Injection** (`guardrails.screen_injection` + the model's own flag): customer text is wrapped as data it cannot close; the model has no tools; output must match a strict JSON schema; a flagged message always needs approval; nothing in the text can change priority or routing.
4. **Policy** (`policy.decide`): deterministic, tested, in one reviewed file.
5. **Human approval**: Slack card (only listed approvers) or console; the service re-checks the approver; reasons required to reject or change; every decision in the audit log.
6. **Kill switch**: admin "stop all writes" holds every external action.

## What reaches which system

| Where | What it gets |
|---|---|
| Model provider | Redacted text, account name, channel. No tier, ARR or personal data. Zero-retention setting required. |
| Slack approval card | Redacted text, escaped (no mentions or links can be injected), first 2,500 characters, link to the console |
| Jira | Redacted text, summary, category, priority and why |
| Salesforce | Redacted text and summary on the Task or Case |
| Console | Redacted by default; approvers can reveal originals, which is logged |
| n8n execution history | Errors only, kept 7 days |

## Permissions (least privilege)

| Identity | Can | Cannot |
|---|---|---|
| Slack bot | Read the intake channel it is invited to; post; DM; react; read user profiles and emails | Read other channels, files, admin |
| Jira `triage-bot` | Create issues and comments, search | Delete, transition, administer (Jira Free cannot enforce this: see free-tier-limits.md) |
| Salesforce integration user | Read Account, Contact, Opportunity, User; create Task and Case; upsert Case by `Triage_Key__c` | Edit or delete Accounts or Opportunities; view all data; export |
| n8n | Call the service with the service token; hold Slack, Jira, Salesforce, PagerDuty, Twilio credentials | Read environment variables from Code nodes |
| Triage service (`triage_app` role) | Read and write requests, actions, settings; insert approvals and audit entries | Update or delete approvals or the audit log |
| Approvers (Slack ids in `APPROVER_SLACK_IDS`) | Approve, reject, edit | Change phase or stop writes |
| Admins (`TRIAGE_ADMIN_TOKEN`) | Change phase, stop and resume writes, release held actions | |

## The first two weeks
- Days 1-3 **shadow**: nothing is written; approvers label what the system should have done (this is the first real eval data).
- Rest of weeks 1-2 **gated**: every Salesforce and Jira write is approved; internal notices and real P1 pages run so approvers aren't asked to click through low-risk items.
- Move to **assisted** only when the gates in eval-plan.md pass on real data and a named owner signs off; the change is a typed-confirmation admin action, logged.
