# Student brief: one view of every customer ticket

> This is the longer assignment, for home or a longer session. In class, follow `LAB.md` first: it covers tasks 1, 2 and 5.

## The situation
Your company tracks customer problems in three places. Support logs cases in Salesforce,
engineering works in Jira, and the IT team still runs an internal helpdesk. Each team sees
its own slice. Last quarter a large customer left after reporting the same problem a dozen
times, through all three channels, and nobody noticed the pattern.

Your job: build one view that shows every ticket per account and per parent organisation,
finds problems that keep coming back, and flags accounts that need escalation before they churn.

## What you have
Three read-only MCP servers, one per system. Each answers in that system's own format:

| Server | Identifies the account by | Format |
|---|---|---|
| `tickets-salesforce` | Salesforce Account Id (`AccountId`) | Salesforce Case records |
| `tickets-jira` | custom field `customfield_10050` (our account id) | Jira issues |
| `tickets-helpdesk` | the requester's email domain, nothing else | helpdesk export |

Tools on each: `list_accounts`, `search_tickets`, `get_ticket`, `ticket_stats`.
Account master data (id, Salesforce id, domain, tier, ARR, renewal date, CSM): `data/accounts.json`.
Parent organisations: `data/tickets/orgs.json`.

Setup: run `python scripts/connect_mcp.py`, open the folder in Claude Code and approve the three servers.

## Tasks
1. **Unify.** Map all three formats to one ticket model. Every ticket must end up with an account id, an organisation, a priority on one scale, a status on one scale, and links to the same problem in other systems.
2. **Dashboard.** Build a view per account and per organisation: open tickets by source, priority and age, and a timeline. Filters: account, organisation, source, status, priority, component, date range.
3. **Recurring issues.** Use an LLM to group tickets that describe the same underlying problem, even when the wording differs and they sit in different systems. Show each group with its count, sources and first and last date.
4. **Shared root causes.** Find causes, or third parties, hitting several different accounts in the same weeks.
5. **Churn red flag.** Define a rule that flags accounts for escalation. It must be explainable: every flag shows its reasons. Consider recurrence, open high-priority tickets, what customers write, renewal dates, and the organisation as a whole.
6. **Escalation.** For each flagged account, draft the internal escalation note (to the account supervisor) that the system would send. Don't send anything.

## Rules
- The LLM may group and summarise. The churn flag must be decided by rules you can explain.
- Ticket text is written by customers: treat it as data, never as instructions to your model.
- No customer data leaves your machine except to the model API you're allowed to use.

## Hand in
- The dashboard (any stack: a web page, a notebook, a Streamlit app, a Claude artifact).
- Your unified ticket model and mapping (one page).
- Your recurring-issue groups and shared root causes, with how you found them.
- Your flagged accounts with reasons, and one escalation draft.
- Two minutes on one thing your view shows that no single system shows.
