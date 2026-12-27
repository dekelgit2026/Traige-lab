# 4. Jira (Free plan)

**What Free changes:** up to 10 users; every user can see every project (no project
roles or issue security), and audit logs aren't available. So security reports go to
Jira as a one-line ticket labelled `security`, with the details only in Slack
`#security-private` (decision D7). Upgrade to Standard before real security reports arrive.

## Project
1. Jira > **Projects** > **Create project** > Software development > **Kanban** > team-managed is fine.
2. Name **Support**, key **SUP**. If you use another key, change `project: SUP` in `config/policy.yaml` routing.
3. Issue types needed: **Bug** and **Task** (both exist by default). Feature requests become Tasks with the label `idea`.

## Priorities
The workflow maps P1 to P4 to Jira's default priorities:

| Triage | Jira |
|---|---|
| P1 | Highest |
| P2 | High |
| P3 | Medium |
| P4 | Low |

Check Project settings > Issue types > Bug shows the **Priority** field on the create screen. If it doesn't, add it (team-managed: drag Priority into the Bug fields). If your site uses other priority names, edit `jiraPrio` in `scripts/build_n8n_workflows.py` and regenerate.

## Labels used
Created automatically on first use: `tri-<id>` (idempotency key; don't remove it), `tier-override`, `security`, `idea`.

## Bot identity and token
- Best: a separate Atlassian account `triage-bot@yourco` invited to the site (uses one of the 10 Free seats). Simplest at first: your own account.
- id.atlassian.com > Security > **API tokens** > Create. Tokens expire (up to one year): set a reminder.
- n8n credential **Jira triage-bot** (Jira SW Cloud API): email, the token, domain `https://YOUR-SITE.atlassian.net`. Also set `jira_base_url` in the Config node.

## Check
In n8n, open workflow 03 > node "Jira: already created?" > Test step with a sample: a 200 reply with `issues: []` means the credential works.
