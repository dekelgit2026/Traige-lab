# 9. MCP servers over the ticket sources

Four read-only MCP servers give Claude the tickets from Salesforce, Jira and the internal
helpdesk, plus a unified account view. They run on your laptop over the mock data in
`data/tickets/`: no accounts, keys or connections needed.

## Install
```bash
pip install -r services/triage/requirements.txt     # includes mcp>=2,<3
```

## Claude Code
The repository has a `.mcp.json`, so Claude Code offers the four servers when you open the
folder (approve them once). Or add them by hand from the repository root:
```bash
claude mcp add tickets-account360 -e PYTHONPATH=services/sources -- python -m ticketsrc.mcp_server --source account360
claude mcp add tickets-salesforce -e PYTHONPATH=services/sources -- python -m ticketsrc.mcp_server --source salesforce
claude mcp add tickets-jira       -e PYTHONPATH=services/sources -- python -m ticketsrc.mcp_server --source jira
claude mcp add tickets-helpdesk   -e PYTHONPATH=services/sources -- python -m ticketsrc.mcp_server --source helpdesk
```
Check with `/mcp` inside Claude Code. Try: "Which accounts are at churn risk, and why?"

## Claude Desktop
Settings > Developer > Edit Config, and add (use full paths on your machine; on Windows use
`python` and backslashes):
```json
{
  "mcpServers": {
    "tickets-account360": {
      "command": "python",
      "args": ["-m", "ticketsrc.mcp_server", "--source", "account360"],
      "env": {"PYTHONPATH": "/full/path/to/triage-system/services/sources"}
    }
  }
}
```
Restart Claude Desktop.

## Over HTTP (for n8n or remote clients)
```bash
PYTHONPATH=services/sources python -m ticketsrc.mcp_server --source account360 --http 8765
# or in Docker: docker compose --profile mcp up -d account360-mcp
```
The server listens on `http://127.0.0.1:8765/mcp`. It has no sign-in, so keep it on
localhost or behind the same VPN as the n8n editor. Claude on the web can't reach your
laptop; for that it needs a public HTTPS address and sign-in, which is a production step.

## Check
```bash
```
