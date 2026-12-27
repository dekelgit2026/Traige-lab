# Open decisions (with the default the pack is built on)

Nothing here blocks the build: each has a default already in the code or config.
Change a default by editing the file named.

| # | Decision | Default in the pack | Recommended | Where to change |
|---|---|---|---|---|
| D1 | Who writes to Salesforce and Jira | n8n only; Workato left out | Same. Add Workato later only if IT wants governed recipes (it costs about $20k to $180k a year) | n8n workflow 03 |
| D2 | Top accounts: always P1, or a floor | `force_p1` (your original rule), with paging only for real P1 severity | `floor`: VIP at least P2, ICP at least P3, top billing at least P2. Forcing everything to P1 makes P1 mean nothing to support | `config/policy.yaml` `priority_override.mode` |
| D3 | What needs approval in weeks 1-2 | Every Salesforce and Jira write; internal Slack notices and real P1 pages run alone | Same | `policy.yaml` `phases.gated` |
| D4 | Which model in production | Cascade, Anthropic (Haiku 5.5 then Sonnet 5.6) | Decide after the eval on real data | `.env` `PRIMARY_PROVIDER`, `CASCADE_VENDOR` |
| D5 | What "top billing" means | ARR >= $250,000 | Confirm the number with finance, or switch to "top 20 by ARR" | `policy.yaml` `rules.top_billing` |
| D6 | Slack intake | One internal channel `#customer-requests` where staff paste or forward | Same on Slack Free. Customer-facing shared channels need Slack Connect (Pro or higher) | `CONFIG` in workflow 01 |
| D7 | Security bugs on Jira Free | Minimal SUP ticket labelled `security`; details only in private `#security-private` | Upgrade to Jira Standard when real security reports start, for issue security levels | `policy.yaml` `routing.security` |
| D8 | Approvers and P1 timing | Two placeholder Slack ids; P1 approval due in 15 min, approver paged at 30 | Name 2 to 3 approvers and a weekend rota | `.env` `APPROVER_SLACK_IDS`, `policy.yaml` `sla_hours` |
| D9 | Customer acknowledgement | Off in shadow; fixed template for verified known senders after that | Keep the fixed template; no model-written replies until autonomous | `policy.yaml` `customer_ack` |
| D10 | WhatsApp voice | Built and tested, off by default | Turn on after week 2, only for known contact numbers | `.env` Twilio settings, workflow 01 |
| D11 | Hosting | Laptop -> one VM for staging and the first production weeks -> AWS | Same; AWS only when volume or compliance needs it | `infra/` |
| D12 | Real data for the eval | 46 synthetic cases | Label 300 to 500 shadow-phase messages | `tests/` |
| D14 | Churn flag effect on triage | High risk: a person approves every request from that account, and the supervisor gets a Slack DM with the reasons | Same; consider medium too after a month of data | `policy.yaml` `account_health` |
| D15 | Where ticket history comes from | JSON exports in `data/tickets/` (mock) | Read-only live adapters for Salesforce Cases and Jira first; helpdesk export nightly | `ticketsrc/adapters.py` |
| D13 | Legal | Not started | Data processing agreements with the three model providers and Twilio; customer notice if required by contract | Outside the code |

## Steps that need your approval in the tools
I had read-only permission and could not reach Jira or Slack from my session, so none of these are done:

**Jira**
1. Create project `SUP` (Jira Software, team-managed is fine on Free) with issue types Bug and Task.
2. Create a user `triage-bot` (or use your own account at first) and an API token for it.
3. Add labels as needed (they are created on first use): `ai-triaged`, `tier-override`, `security`, `idea`, `tri-<id>`.
4. Optional: one test issue to check the n8n credential.

**Slack**
1. Create channels `#customer-requests` (intake), `#triage-approvals`, `#support-escalations`, `#triage-ops`, private `#security-private`.
2. Create the Slack app from `docs/setup/slack-app-manifest.yaml`, install it, invite it to those channels.

**Salesforce**
1. Create the custom fields in docs/setup/05-salesforce.md, the integration user and the Connected App.
2. Import the mock data in `data/salesforce/` (accounts, contacts, leads; see 05-salesforce.md part 4).
