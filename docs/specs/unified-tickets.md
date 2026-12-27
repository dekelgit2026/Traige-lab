# Unified tickets, account view and churn risk

**Why:** a customer's problems are spread across Salesforce cases, Jira issues and the
internal helpdesk. Nobody sees that Atlas has reported the same dashboard timeout ten
times through three channels, or that three accounts of one parent company hit the
same API limit. This layer joins the systems per account and organisation, finds
recurring issues and shared root causes, and turns them into an explainable churn
signal. The triage system uses the signal; the lab exercise teaches it.

## Sources and how each identifies the account

| Source | Native shape (`data/tickets/`) | Account match | Links to other systems |
|---|---|---|---|
| Salesforce | Case records (`salesforce_cases.json`) | `AccountId` = Salesforce Account Id | `Jira_Key__c` |
| Jira | Issues (`jira_issues.json`) | custom field `customfield_10050` = our account id | `customfield_10070` = Salesforce Case Id |
| Internal helpdesk | Ticket export (`helpdesk_tickets.json`) | requester's email domain only | `related` list |

Parent organisations are in `orgs.json`; an account with no parent is its own organisation.
Today every source reads a JSON export. A live adapter (Salesforce REST, Jira REST, the
helpdesk API, or the n8n credentials the build already has) only has to return the same
unified dicts; nothing above it changes.

## Unified ticket

| Field | Notes |
|---|---|
| `uid` | `salesforce:<Id>`, `jira:<key>`, `helpdesk:<id>` |
| `source`, `source_id` | |
| `account_id`, `account_name`, `org_id`, `org_name` | from the directory |
| `title`, `description`, `component` | component = product area (Salesforce `Product_Area__c`, Jira component, helpdesk tag) |
| `priority` | P1 to P4 (Salesforce High maps to P2: Salesforce has no "critical" by default) |
| `status` | open, in_progress, resolved |
| `created_at`, `resolved_at` | ISO 8601 |
| `root_cause`, `third_party` | filled when resolved / when known |
| `links` | uids in other systems; made two-way on load, so a chain is visible from any end. Jira also links duplicates (`issuelinks`) |
| `epic` | Jira only: `{key, name}` of the feature area the bug belongs to (the issue's parent epic) |
| `release` | Jira only: `{affects, fix, introduced_in}`. Found in, fixed in, and the release that introduced the defect when traced (`customfield_10090`) |

Code: `services/sources/ticketsrc/adapters.py`.

## Views (`ticketsrc/analytics.py`)

| View | What it answers |
|---|---|
| `account_360(account)` | Facts, churn risk with reasons, tickets per source, recurring issues, open and recent tickets |
| `recurring_issues(account or org, days=90, min_count=3)` | The same problem coming back, across systems |
| `shared_root_causes(days=30)` | A third party or internal cause hitting several accounts at once |
| `churn_risk(account)` | 0 to 100 score, level, and the reasons |
| `org_risk(org)` | The parent organisation's risk, including issues no single account shows |
| `ticket_reach(uid)` | The customers behind one ticket through its links: how each reported it (Salesforce, helpdesk, Jira) and the state of every report |
| `release_impact()` | For each release that introduced bugs: the bugs, the customers and ARR behind them, and what is still open |
| `is_managed(account)` | Managed = a named CSM. Without one the account is covered only by its supervisor |

**Grouping recurring issues.** Baseline (no model): same component, and title words overlap
or the same resolved root cause. Passing a `labeler` (for example one LLM call per ticket
through the LiteLLM gateway that returns a short issue name) groups by that label instead.
The model only groups; it never sets the score.

**Churn score** (code, explainable; weights in `WEIGHTS`):

| Signal | Points |
|---|---|
| Recurring issue in 90 days: 3 or 4 tickets / 5 or more | 25 / 35 |
| Each open P1 or P2 ticket (max 30) | 10 |
| Churn language in a recent ticket ("alternatives", "won't renew", "frustrated", ...) | 25 |
| Renewal within 60 days while problems are open or recurring | 15 |
| Issue reopened across systems | 10 |
| Organisation: same issue across 2+ of its accounts / 2+ accounts elevated | +35 / +10 |

Levels: high 60+, medium 35 to 59, low below 35.

## How the triage system uses it

1. At start-up the service computes a health snapshot for every account (`main.attach_account_health`); `/healthz` shows how many accounts have one.
2. `policy.decide`: a request from an account at a level in `account_health.review_levels` (default: high) always needs a person (`churn_risk_account:high`), and the account supervisor gets a Slack DM with the reasons (template `churn_watch`), unless the request is itself a churn message, which already goes to the supervisor.
3. Turn it off with `account_health.enabled: false` in `config/policy.yaml`.

Not yet: refreshing the snapshot during the day (backlog: recompute nightly or when n8n writes a ticket), and showing the reasons on the Slack approval card and in the console.

## MCP servers (`ticketsrc/mcp_server.py`)

Four read-only servers on the MCP Python SDK 2.x:

| Server | Answers in | Tools |
|---|---|---|
| `salesforce` | Salesforce Case records | list_accounts, search_tickets, get_ticket, ticket_stats |
| `jira` | Jira issues | same, plus list_releases |
| `helpdesk` | helpdesk tickets | same |
| `account360` | unified tickets and views | the four above plus account_overview, org_overview, recurring_issues, shared_root_causes, at_risk_accounts, ticket_reach, release_impact |

Every tool is marked read-only. Ticket text is customer-written, so the server instructions
tell the client to treat it as data. Setup for Claude Code and Claude Desktop:
docs/setup/09-mcp-sources.md.

## Live feed

`scripts/simulate_events.py` writes `data/live/incoming/*.json` (one file per new or changed ticket, in the source system's own format, with an `event` envelope) and `data/live/state.json` (the simulated clock). `adapters.native_records` merges the feed over the base export (same id replaces), `adapters.releases` does the same for releases, and `adapters.default_as_of` returns the simulated clock, else `data/tickets/meta.json`, else the real time. The MCP `Data` class reloads when the folder or the clock changes. Set `LIVE_DIR` to read another folder; the tests point it at an empty one.

## Data

308 invented tickets over 180 days: Salesforce 116, Jira 103, helpdesk 89.

