"""Step 2 of the lab: YOUR dashboard. It works now, but it shows only one of the three systems.

    python scripts/my_dashboard.py            # writes gui/my-dashboard.html, then open that file

What happens: ask each MCP server for its tickets -> translate them to one shape -> write one page.
Your job, with Claude: fill in from_jira and from_helpdesk, group by customer, and write the rule in churn_flag.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS = json.loads((ROOT / "data" / "accounts.json").read_text(encoding="utf-8"))["accounts"]
LINKS_FILE = ROOT / "gui" / "my-links.json"     # step 3: {"SUP-201": "https://yourname.atlassian.net/browse/SUP-1"}


# ---------------------------------------------------------------- 1. read: one MCP server per system
async def read_source(source: str) -> list[dict]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    env = {**os.environ, "PYTHONPATH": str(ROOT / "services" / "sources"), "PYTHONUTF8": "1"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "ticketsrc.mcp_server", "--source", source], env=env, cwd=str(ROOT))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
        await session.initialize()
        res = await session.call_tool("search_tickets", {"limit": 200})
        return [json.loads(c.text) for c in res.content]


# ---------------------------------------------------------------- 2. translate: three formats, one ticket shape
# Every ticket ends up as: id, source, account_id, title, priority (P1-P4), status (open | in_progress | resolved), created
def from_salesforce(rec: dict) -> dict:
    account = next((a for a in ACCOUNTS if a["sf_id"] == rec["AccountId"]), None)
    return {
        "id": rec["Id"], "source": "salesforce", "account_id": account["id"] if account else None, "title": rec["Subject"],
        "priority": {"Critical": "P1", "High": "P2", "Medium": "P3", "Low": "P4"}[rec["Priority"]],
        "status": {"New": "open", "Working": "in_progress", "Escalated": "in_progress", "Closed": "resolved"}[rec["Status"]],
        "created": rec["CreatedDate"],
    }


def from_jira(issue: dict) -> dict | None:
    return None         # TODO: Jira knows the customer by fields.customfield_10050


def from_helpdesk(ticket: dict) -> dict | None:
    return None         # TODO: the helpdesk knows only the requester's email address


TRANSLATE = {"salesforce": from_salesforce, "jira": from_jira, "helpdesk": from_helpdesk}


# ---------------------------------------------------------------- 3. decide: a rule you can explain, never a model
def churn_flag(account: dict, tickets: list[dict]) -> list[str]:
    """The reasons this customer might leave. An empty list means no flag."""
    return []           # TODO: for example, count open P1 and P2 tickets, and look at account["renewal_date"]


# ---------------------------------------------------------------- 4. show: one page, no server needed
PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>My ticket dashboard</title>
<style>
 body{font:16px/1.5 system-ui,sans-serif;margin:32px auto;max-width:1000px;padding:0 16px;color:#1d2433}
 table{border-collapse:collapse;width:100%} th,td{text-align:left;padding:8px;border-bottom:1px solid #dde2ea}
 .cards{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0} .card{border:1px solid #dde2ea;border-radius:8px;padding:12px 20px}
 .card b{display:block;font-size:28px} .flag{color:#a3201d;font-weight:600}
</style>
<h1>My ticket dashboard</h1><div class="cards" id="cards"></div>
<h2>Customers</h2><table><thead><tr><th>Customer</th><th>Open tickets</th><th>All tickets</th><th>Flag</th></tr></thead><tbody id="customers"></tbody></table>
<h2>Open tickets</h2><table><thead><tr><th>Ticket</th><th>System</th><th>Priority</th><th>Title</th></tr></thead><tbody id="tickets"></tbody></table>
<script type="application/json" id="data">__DATA__</script>
<script>
// Ticket text was written by customers, so it is only ever added as text, never as HTML.
const D = JSON.parse(document.getElementById('data').textContent);
const el = (tag, text, cls) => { const e = document.createElement(tag); e.textContent = text; if (cls) e.className = cls; return e; };
const row = (id, cells) => { const tr = document.createElement('tr'); cells.forEach(c => { const td = document.createElement('td'); td.append(c); tr.append(td); }); document.getElementById(id).append(tr); };
const open = D.tickets.filter(t => t.status !== 'resolved');
for (const s of ['salesforce', 'jira', 'helpdesk']) { const c = el('div', '', 'card'); c.append(el('b', D.tickets.filter(t => t.source === s).length), s); document.getElementById('cards').append(c); }
D.customers.forEach(c => row('customers', [c.name, String(c.open), String(c.total), el('span', c.reasons.join('; '), 'flag')]));
open.sort((a, b) => a.priority.localeCompare(b.priority)).forEach(t => {
  let id = t.id; if (D.links[t.id]) { id = el('a', t.id); id.href = D.links[t.id]; id.target = '_blank'; id.rel = 'noopener'; }
  row('tickets', [id, t.source, t.priority, t.title]); });
</script></html>"""


async def main() -> None:
    raw = dict(zip(TRANSLATE, await asyncio.gather(*(read_source(s) for s in TRANSLATE))))
    tickets = [t for source, records in raw.items() for t in map(TRANSLATE[source], records) if t]
    customers = []
    for a in ACCOUNTS:
        mine = [t for t in tickets if t["account_id"] == a["id"]]
        customers.append({"name": a["name"], "total": len(mine), "open": sum(t["status"] != "resolved" for t in mine),
                          "reasons": churn_flag(a, mine)})
    links = json.loads(LINKS_FILE.read_text(encoding="utf-8")) if LINKS_FILE.exists() else {}
    links = {k: v for k, v in links.items() if str(v).startswith("https://")}
    data = json.dumps({"tickets": tickets, "customers": customers, "links": links}).replace("<", "\\u003c")
    out = ROOT / "gui" / "my-dashboard.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(PAGE.replace("__DATA__", data), encoding="utf-8")
    for source, records in raw.items():
        print(f"{source:<11} read {len(records):>3}   on the dashboard {sum(t['source'] == source for t in tickets):>3}")
    print(f"Open {out}")


if __name__ == "__main__":
    asyncio.run(main())
