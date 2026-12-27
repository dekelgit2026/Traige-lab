"""Simulates live activity in the three ticket systems, so a dashboard can be tested against data that changes.

A real integration sees new tickets arrive and old ones change. This script plays a short story
(new cases, a customer who turns hostile, a hotfix release that closes bugs) into a feed:

    data/live/incoming/0001_helpdesk_HD-6001.json    one small file per new or changed ticket
    data/live/state.json                             the simulated clock and how far the story has played

Each file holds {"event": {...}, "record": <the ticket in its own system's format>}. A record with
an id that already exists replaces it (an update), like a real export or API. Two ways to read it:

  * the folder   : poll data/live/incoming/*.json, the way a pipeline picks up files dropped by SFTP or a
                   nightly export (for example the n8n "Read/Write Files" node on a schedule)
  * the servers  : the MCP servers merge the feed into every answer and reload on their own

Standard library only. Usage:

    python scripts/simulate_events.py --status           # where are we
    python scripts/simulate_events.py --step             # play the next step of the story
    python scripts/simulate_events.py --all              # play everything that is left
    python scripts/simulate_events.py --run --interval 20   # one step every 20 seconds, like live traffic
    python scripts/simulate_events.py --reset            # back to the base dataset
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TICKETS = Path(os.getenv("TICKETS_DIR") or ROOT / "data" / "tickets")
LIVE = Path(os.getenv("LIVE_DIR") or ROOT / "data" / "live")
ACCOUNTS = {a["id"]: a for a in json.loads((ROOT / "data" / "accounts.json").read_text(encoding="utf-8"))["accounts"]}
CAUSE = "release 4.2.0 regression: notification digest v2"
EPICS = {e["component"]: e for e in json.loads((TICKETS / "jira_epics.json").read_text(encoding="utf-8"))["epics"]}
_BASE = {"salesforce": ("salesforce_cases.json", "records", "Id"), "jira": ("jira_issues.json", "issues", "key"),
         "helpdesk": ("helpdesk_tickets.json", "tickets", "ticket_id")}
START = datetime.fromisoformat(json.loads((TICKETS / "meta.json").read_text(encoding="utf-8"))["as_of"])


# ---------------------------------------------------------------- reading the current state of a ticket
def _feed() -> list[dict]:
    inbox = LIVE / "incoming"
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(inbox.glob("*.json"))] if inbox.is_dir() else []


def current(source: str) -> dict[str, dict]:
    fname, key, idf = _BASE[source]
    rows = {r[idf]: r for r in json.loads((TICKETS / fname).read_text(encoding="utf-8"))[key]}
    for ev in _feed():
        if ev["event"]["source"] == source and "record" in ev:
            rows[ev["record"][idf]] = ev["record"]
    return rows


# ---------------------------------------------------------------- building records in each system's format
def sf_case(n: int, acc: str, subject: str, body: str, prio: str, comp: str, at: datetime, jira: str | None = None,
            third: str | None = None) -> dict:
    a = ACCOUNTS[acc]
    return {"Id": f"500MOCK{n:08d}", "CaseNumber": f"{1000 + n:08d}", "AccountId": a["sf_id"], "Account": {"Name": a["name"]},
            "Subject": subject, "Description": body, "Status": "New", "Priority": prio, "Origin": "Email", "Type": "Problem",
            "CreatedDate": at.isoformat(), "ClosedDate": None, "Product_Area__c": comp, "Root_Cause__c": None,
            "Third_Party__c": third, "Jira_Key__c": jira, "SuppliedEmail": f"ops@{a['domain']}"}


def jira_issue(n: int, acc: str, title: str, body: str, prio: str, comp: str, at: datetime, introduced: str | None = None,
               sf_case_id: str | None = None) -> dict:
    a, e = ACCOUNTS[acc], EPICS[comp]
    return {"key": f"SUP-{n}", "fields": {
        "summary": f"[{a['name']}] {title}", "description": body, "issuetype": {"name": "Bug"}, "priority": {"name": prio},
        "status": {"name": "To Do"}, "labels": [f"acct-{acc}"], "components": [{"name": comp}], "created": at.isoformat(),
        "resolutiondate": None, "customfield_10050": acc, "customfield_10060": None, "customfield_10070": sf_case_id,
        "customfield_10080": None, "parent": {"key": e["key"], "fields": {"summary": e["name"], "issuetype": {"name": "Epic"}}},
        "versions": [{"name": "4.2.1"}], "fixVersions": [], "customfield_10090": introduced, "issuelinks": []}}


def helpdesk(n: int, acc: str, subject: str, body: str, severity: int, comp: str, at: datetime, related: list[str] | None = None,
             extra_tags: list[str] | None = None) -> dict:
    return {"ticket_id": f"HD-{n}", "requester": f"ops@{ACCOUNTS[acc]['domain']}", "subject": subject, "body": body,
            "severity": severity, "state": "open", "opened_at": at.isoformat(), "solved_at": None,
            "tags": [comp] + (extra_tags or []), "root_cause": None, "related": related or []}


def closed(source: str, rec: dict, at: datetime, cause: str | None, fix: str | None = None) -> dict:
    r = json.loads(json.dumps(rec))
    if source == "salesforce":
        r.update(Status="Closed", ClosedDate=at.isoformat(), Root_Cause__c=cause)
    elif source == "jira":
        r["fields"].update(status={"name": "Done"}, resolutiondate=at.isoformat(), customfield_10060=cause,
                           fixVersions=[{"name": fix}] if fix else r["fields"].get("fixVersions", []))
    else:
        r.update(state="solved", solved_at=at.isoformat(), root_cause=cause)
    return r


# ---------------------------------------------------------------- the story
def story() -> list[dict]:
    """Each step: when it happens (hours after the dataset's own 'today'), what a person would say about it, and
    a function that returns the changes as [(source, record), ...] and an optional release."""
    def t(h): return START + timedelta(hours=h)

    def s1():
        return [("helpdesk", helpdesk(6001, "ACC-003", "SSO login loop is back for the whole school",
                                       "Frustrated: this was supposedly fixed. We need it resolved before our renewal.", 2, "login", t(3)))]

    def s2():
        export_bug = next(k for k, r in current("jira").items()
                          if r["fields"]["customfield_10050"] == "ACC-001" and "Export truncates" in r["fields"]["summary"])
        return [("salesforce", sf_case(200, "ACC-001", "Export incomplete for the third time",
                                       "Rows are missing again. We are now talking to other vendors.", "High", "export", t(20), jira=export_bug))]

    def s3():
        return [("salesforce", sf_case(201, "ACC-008", "Weekly summary arrives twice", "Same duplicate messages as other customers see.",
                                       "Medium", "notifications", t(26), jira="SUP-201"))]

    def s4():
        return [("jira", jira_issue(204, "ACC-008", "Weekly summary still duplicated for scheduled teams after 4.2.1",
                                    "The hotfix did not cover scheduled teams.", "High", "notifications", t(30), introduced="4.2.0",
                                    sf_case_id="500MOCK00000201")),
                ("helpdesk", helpdesk(6002, "ACC-002", "Duplicates continue for our scheduled team",
                                      "Still getting the summary twice after the hotfix.", 3, "notifications", t(31), related=["SUP-204"]))]

    def s5():
        return [("helpdesk", helpdesk(6003, "ACC-006", "Payments marked unpaid again",
                                      "Customers paid but invoices stay unpaid. We are comparing alternatives before our January renewal.",
                                      2, "billing", t(48), extra_tags=["paybridge"]))]

    def s6():
        return [("salesforce", sf_case(202, "ACC-007", "Invoice shows unpaid after payment", "Payment confirmation arrived hours late.",
                                       "Medium", "billing", t(56), third="PayBridge"))]

    def s7():
        return [("jira", jira_issue(205, "ACC-001", "Export truncates again, regression of the earlier fix",
                                    "Large exports are cut at 10k rows again.", "High", "export", t(70), sf_case_id="500MOCK00000200"))]

    def s8():
        at = t(75)
        out = []
        for key in ("SUP-203", "SUP-204"):
            out.append(("jira", closed("jira", current("jira")[key], at, CAUSE, "4.2.2")))
        sf, hd = current("salesforce"), current("helpdesk")
        for r in sf.values():
            if r.get("Jira_Key__c") in ("SUP-203", "SUP-201") and r["Status"] != "Closed" and r["CreatedDate"] > t(-24 * 15).isoformat():
                out.append(("salesforce", closed("salesforce", r, at, CAUSE)))
        for r in hd.values():
            if set(r["related"]) & {"SUP-201", "SUP-204"} and r["state"] != "solved":
                out.append(("helpdesk", closed("helpdesk", r, at, CAUSE)))
        return out

    return [
        {"h": 3, "say": "Brightpath reports the SSO login loop again, and says they are frustrated before renewal", "do": s1},
        {"h": 20, "say": "Northwind reports the export bug a third time and mentions other vendors", "do": s2},
        {"h": 26, "say": "A fifth customer (Vector Mobility) reports the duplicate weekly summary, linked to SUP-201", "do": s3},
        {"h": 30, "say": "The duplicates persist after hotfix 4.2.1: new bug SUP-204, with a helpdesk report from Helios", "do": s4},
        {"h": 48, "say": "Lumen Studios (non-managed, renews Jan 15) reports unpaid payments again and is comparing alternatives", "do": s5},
        {"h": 56, "say": "Another PayBridge payment delay, reported by Cedar & Pine", "do": s6},
        {"h": 70, "say": "Northwind's export bug is back as a regression: new bug SUP-205", "do": s7},
        {"h": 75, "say": "Release 4.2.2 ships and closes SUP-203 and SUP-204 and the customer tickets behind them",
         "do": s8, "release": {"name": "4.2.2", "releaseDate": t(75).date().isoformat(), "released": True,
                               "description": "Fix: weekly summary duplicates for scheduled teams and the mobile preview"}},
    ]


# ---------------------------------------------------------------- the feed
def _state() -> dict:
    f = LIVE / "state.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"next_step": 0, "events": 0, "sim_now": START.isoformat()}


def _write(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
    os.replace(tmp, path)                  # a pipeline watching the folder never sees half a file


def play_step() -> str | None:
    st, steps = _state(), story()
    if st["next_step"] >= len(steps):
        return None
    step = steps[st["next_step"]]
    at = START + timedelta(hours=step["h"])
    n = st["events"]
    summary = step["say"]
    changes = step["do"]()
    for source, rec in changes:
        n += 1
        idf = _BASE[source][2]
        rid = rec[idf]
        is_new = rid not in current(source)
        ev = {"seq": n, "at": at.isoformat(), "type": "created" if is_new else "updated", "source": source, "id": rid, "summary": summary}
        _write(LIVE / "incoming" / f"{n:04d}_{source}_{rid}.json", {"event": ev, "record": rec})
    if "release" in step:
        n += 1
        ev = {"seq": n, "at": at.isoformat(), "type": "release_published", "source": "jira", "id": step["release"]["name"], "summary": summary}
        _write(LIVE / "incoming" / f"{n:04d}_release_{step['release']['name']}.json", {"event": ev, "release": step["release"]})
    _write(LIVE / "state.json", {"next_step": st["next_step"] + 1, "total_steps": len(steps), "events": n, "sim_now": at.isoformat()})
    return f"[{at:%b %d %H:%M}] {summary}  ({len(changes)} ticket change{'s' if len(changes) != 1 else ''})"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--status", action="store_true"); g.add_argument("--step", nargs="?", const=1, type=int, metavar="N")
    g.add_argument("--all", action="store_true"); g.add_argument("--run", action="store_true"); g.add_argument("--reset", action="store_true")
    ap.add_argument("--interval", type=float, default=20, help="seconds between steps with --run")
    a = ap.parse_args()
    if a.reset:
        shutil.rmtree(LIVE, ignore_errors=True)
        print("feed cleared; the dashboards show the base dataset again")
    elif a.status:
        st = _state()
        print(f"simulated time {st['sim_now']}; step {st['next_step']} of {len(story())}; {st['events']} files in {LIVE / 'incoming'}")
    else:
        count = 1 if a.step is None and not (a.all or a.run) else (10 ** 6 if a.all or a.run else a.step)
        for i in range(count):
            line = play_step()
            if line is None:
                print("the story is finished; use --reset to start over")
                break
            print(line, flush=True)
            if a.run and _state()["next_step"] < len(story()):
                time.sleep(a.interval)


if __name__ == "__main__":
    main()
