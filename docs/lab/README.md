# Lab: one view of every customer ticket

Students build a unified dashboard over tickets that live in three systems (Salesforce,
Jira and an internal helpdesk), per account and per organisation, and use an LLM to find
recurring issues, shared root causes and accounts heading toward churn.

Each ticket system is a read-only MCP server over mock data in its own native format, so nobody
needs a real Salesforce or helpdesk account. The dashboard then connects to real tools: Slack
through n8n, the student's own Jira, and LangSmith.

| File | For |
|---|---|
| [../../student/LAB.md](../../student/LAB.md) | Students: the five steps in class, with the prompts |
| [student-brief.md](student-brief.md) | Students: the longer assignment, for home or a longer session |
| [build-your-own-mcp.md](build-your-own-mcp.md) | Students: turn their own data or API into an MCP server with one prompt |

## The 85 minutes in class
| Step | Min | Goal | Done when |
|---|---|---|---|
| 1 Connect | 10 | Three ticket systems to Claude, over MCP | `/mcp` lists three servers |
| 2 Build | 35 | One shared dashboard, and a risk rule with reasons | All 308 tickets, none unmatched, one flag |
| 3 Plug in | 20 | Slack through n8n, and a link to Jira | The brief is in Slack; one ticket opens Jira |
| 4 Trace and score | 15 | LangSmith | One trace and one score |
| 5 Share | 5 | | Two students show their dashboard |
