# Free-tier limits and where they affect the plan

Checked Dec 22-23, 2026 on each vendor's pricing and help pages. Free tiers are fine
to build and test on; three of the limits change the design, and all three are
already handled in the pack.

| Tool and plan | Limit | Effect on the plan | What the pack does |
|---|---|---|---|
| **Slack Free** | No Slack Connect: people from other companies can't join your channels (only 1:1 DMs) | Customers can't post in a shared "dedicated channel" | Intake channel is internal: staff paste or forward customer messages there; email is the main customer channel. Senders posting from your own domains are marked "relayed", never verified (decision D6) |
| | Messages and files older than 90 days hidden | Old approval cards disappear from Slack | The service keeps every request, approval and audit entry in Postgres |
| | Up to 10 apps and integrations | One app is enough | One app (`triage-bot`) |
| | No Workflow Builder | Not used | n8n does the workflows |
| **Jira Free** | Up to 10 users | Bot account uses a seat | Your own account can act as the bot at first |
| | No project permissions, roles or issue security; everyone can see everything | Security reports would be visible to all users | Security issues are one-line tickets labelled `security`; details only in private Slack `#security-private` (decision D7) |
| | No audit log | No Jira-side record of who changed tickets | The service's audit log records every create |
| | About 100 outgoing emails a day | Notification emails may stop on busy days | Notices go through Slack, not Jira email |
| | Sites unused for a long time can be deactivated | A paused test site may vanish | Log in at least monthly during the build |
| **Salesforce Developer Edition** | 15,000 API calls per 24 hours, no grace allowance | Fine for testing (3 to 4 calls per routed request); a runaway loop could lock the org for the day | Idempotency check before every create; 03 leases at most 20 actions a minute |
| | Small data and file storage, few user licenses | Can't hold real production data | Use the 12 test accounts; production runs in the company org |
| | Some features differ from paid orgs (e.g. Connected App creation is restricted on newer orgs) | The OAuth app setup screen may differ | Setup guide covers External Client Apps and Connected Apps |
| **n8n Community (self-hosted)** | No SSO, environments, Git sync, log streaming | Editor access is by n8n user and password; no staging/prod promotion | Editor kept private (VPN/Tailscale); workflows generated from a script in Git, so the repo is the source of truth |
| **Gemini API free tier** | Prompts may be used to improve Google's products | Don't send customer text | Use a paid key for anything real; the eval's synthetic cases are fine on any key |
| **PagerDuty Free** | Up to 5 users, basic schedules | Enough for one on-call rota | Optional; without it escalations stay in Slack (06-n8n.md) |
| **Twilio WhatsApp Sandbox** | Testers must join with a code; shared Twilio number | Customers can't use it | Sandbox for testing only; register a sender before real use |

## When to pay
- **Slack Pro:** when customers should post in shared channels.
- **Jira Standard:** before real security reports, for issue security levels and audit logs.
- **Salesforce:** production uses your company org; a full sandbox for staging if available.
- **n8n Business** (about €667 a month): only if you need SSO, environments or Git sync; not needed to launch.

Check current per-user prices on each vendor's pricing page before buying.
