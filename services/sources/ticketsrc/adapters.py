"""Read each ticket source in its native shape and map it to one unified ticket.

Unified ticket (docs/specs/unified-tickets.md):
  uid           "<source>:<source_id>"            stable across systems
  source        salesforce | jira | helpdesk
  source_id     Case Id, issue key, helpdesk ticket id
  account_id    our account id (ACC-...), or None when it can't be matched
  account_name, org_id, org_name
  title, description, component, priority (P1-P4), status (open | in_progress | resolved)
  created_at, resolved_at (ISO 8601), root_cause, third_party
  links         uids of tickets in other systems that this one points to
  reporter      email when the source has one

Every source today reads a JSON export in data/tickets/. A live adapter (Salesforce REST,
Jira REST, the helpdesk's API) only has to return the same unified dicts.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TICKETS_DIR = Path(os.getenv("TICKETS_DIR") or ROOT / "data" / "tickets")
ACCOUNTS_FILE = Path(os.getenv("ACCOUNTS_FILE") or ROOT / "data" / "accounts.json")
LIVE_DIR = Path(os.getenv("LIVE_DIR") or ROOT / "data" / "live")   # event feed written by scripts/simulate_events.py

SOURCES = ("salesforce", "jira", "helpdesk")
_SF_PRIO = {"High": "P2", "Medium": "P3", "Low": "P4", "Critical": "P1"}
_JIRA_PRIO = {"Highest": "P1", "High": "P2", "Medium": "P3", "Low": "P4", "Lowest": "P4"}
_SF_STATUS = {"New": "open", "Working": "in_progress", "Escalated": "in_progress", "Closed": "resolved"}
_JIRA_STATUS = {"To Do": "open", "In Progress": "in_progress", "Done": "resolved"}
_HD_STATUS = {"open": "open", "pending": "in_progress", "solved": "resolved"}


@dataclass
class Directory:
    """Accounts and their parent organisations, with lookups each source needs."""
    accounts: dict[str, dict]
    orgs: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, accounts_file: Path = ACCOUNTS_FILE, tickets_dir: Path = TICKETS_DIR) -> "Directory":
        accounts = {a["id"]: dict(a) for a in json.loads(Path(accounts_file).read_text(encoding="utf-8"))["accounts"]}
        orgs: dict[str, dict] = {}
        org_file = Path(tickets_dir) / "orgs.json"
        if org_file.exists():
            for o in json.loads(org_file.read_text(encoding="utf-8"))["orgs"]:
                orgs[o["org_id"]] = o
                for aid in o["accounts"]:
                    if aid in accounts:
                        accounts[aid]["org_id"], accounts[aid]["org_name"] = o["org_id"], o["name"]
        for a in accounts.values():                      # an account with no parent is its own organisation
            a.setdefault("org_id", f"ORG-{a['id']}")
            a.setdefault("org_name", a["name"])
        return cls(accounts, orgs)

    def by_sf_id(self, sf_id: str) -> dict | None:
        return next((a for a in self.accounts.values() if a.get("sf_id") == sf_id), None)

    def by_domain(self, email_or_domain: str) -> dict | None:
        dom = (email_or_domain or "").rsplit("@", 1)[-1].lower()
        return next((a for a in self.accounts.values() if a.get("domain") == dom), None)


def _base(source: str, sid: str, acc: dict | None, **kw) -> dict:
    return {"uid": f"{source}:{sid}", "source": source, "source_id": sid,
            "account_id": acc["id"] if acc else None, "account_name": acc["name"] if acc else None,
            "org_id": acc.get("org_id") if acc else None, "org_name": acc.get("org_name") if acc else None,
            "release": None, "epic": None, **kw}      # release and epic are only known to Jira


def from_salesforce(rec: dict, d: Directory) -> dict:
    acc = d.by_sf_id(rec.get("AccountId", ""))
    links = [f"jira:{rec['Jira_Key__c']}"] if rec.get("Jira_Key__c") else []
    return _base("salesforce", rec["Id"], acc, title=rec.get("Subject", ""), description=rec.get("Description", ""),
                 component=rec.get("Product_Area__c"), priority=_SF_PRIO.get(rec.get("Priority"), "P3"),
                 status=_SF_STATUS.get(rec.get("Status"), "open"), created_at=rec.get("CreatedDate"),
                 resolved_at=rec.get("ClosedDate"), root_cause=rec.get("Root_Cause__c"),
                 third_party=rec.get("Third_Party__c"), links=links, reporter=rec.get("SuppliedEmail"))


def from_jira(issue: dict, d: Directory) -> dict:
    f = issue["fields"]
    acc = d.accounts.get(f.get("customfield_10050") or "")
    links = [f"salesforce:{f['customfield_10070']}"] if f.get("customfield_10070") else []
    for lk in f.get("issuelinks") or []:                          # e.g. "Duplicate" of another issue
        other = (lk.get("outwardIssue") or lk.get("inwardIssue") or {}).get("key")
        if other:
            links.append(f"jira:{other}")
    title = f.get("summary", "")
    if acc and title.startswith(f"[{acc['name']}] "):
        title = title[len(acc["name"]) + 3:]
    comps = f.get("components") or []
    parent = f.get("parent") or {}
    t = _base("jira", issue["key"], acc, title=title, description=f.get("description", ""),
              component=comps[0]["name"] if comps else None,
              priority=_JIRA_PRIO.get((f.get("priority") or {}).get("name"), "P3"),
              status=_JIRA_STATUS.get((f.get("status") or {}).get("name"), "open"),
              created_at=f.get("created"), resolved_at=f.get("resolutiondate"), root_cause=f.get("customfield_10060"),
              third_party=f.get("customfield_10080"), links=links, reporter=None)
    first = lambda xs: xs[0]["name"] if xs else None
    t["release"] = {"affects": first(f.get("versions") or []), "fix": first(f.get("fixVersions") or []),
                    "introduced_in": f.get("customfield_10090")}          # "Introduced in release"
    t["epic"] = {"key": parent["key"], "name": (parent.get("fields") or {}).get("summary")} if parent.get("key") else None
    return t


def from_helpdesk(t: dict, d: Directory) -> dict:
    acc = d.by_domain(t.get("requester", ""))                # the helpdesk only knows the requester's email
    tags = t.get("tags") or []
    links = []
    for rel in t.get("related") or []:
        links.append(f"jira:{rel}" if rel.startswith("SUP-") else f"salesforce:{rel}")
    third = next((x for x in tags if x not in COMPONENTS), None)
    return _base("helpdesk", t["ticket_id"], acc, title=t.get("subject", ""), description=t.get("body", ""),
                 component=next((x for x in tags if x in COMPONENTS), None),
                 priority=f"P{min(max(int(t.get('severity', 3)), 1), 4)}",
                 status=_HD_STATUS.get(t.get("state"), "open"), created_at=t.get("opened_at"),
                 resolved_at=t.get("solved_at"), root_cause=t.get("root_cause"),
                 third_party=third.title() if third else None, links=links, reporter=t.get("requester"))


COMPONENTS = {"dashboard", "login", "export", "api", "billing", "notifications", "mobile", "reports", "integrations"}


_BASE = {"salesforce": ("salesforce_cases.json", "records", "Id"), "jira": ("jira_issues.json", "issues", "key"),
         "helpdesk": ("helpdesk_tickets.json", "tickets", "ticket_id")}


def live_events(live_dir: Path = LIVE_DIR) -> list[dict]:
    """The event feed: small JSON files dropped into <live_dir>/incoming/, oldest first. Each holds
    {"event": {...}, "record": <a record in the source's own format>} or {"event": {...}, "release": {...}}."""
    inbox = Path(live_dir) / "incoming"
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(inbox.glob("*.json"))] if inbox.is_dir() else []


def native_records(source: str, tickets_dir: Path = TICKETS_DIR, live_dir: Path = LIVE_DIR) -> list[dict]:
    """Records in the source system's own format: the base export plus the live feed.
    A record in the feed replaces the one with the same id (an update) or is added (a new ticket)."""
    if source not in _BASE:
        raise ValueError(f"unknown source {source!r}; use one of {SOURCES}")
    fname, key, idf = _BASE[source]
    rows = {r[idf]: r for r in json.loads((Path(tickets_dir) / fname).read_text(encoding="utf-8"))[key]}
    for ev in live_events(live_dir):
        if ev["event"]["source"] == source and "record" in ev:
            r = ev["record"]
            rows[r[idf]] = r
    return list(rows.values())


def releases(tickets_dir: Path = TICKETS_DIR, live_dir: Path = LIVE_DIR) -> list[dict]:
    f = Path(tickets_dir) / "jira_releases.json"
    by = {r["name"]: r for r in json.loads(f.read_text(encoding="utf-8"))["releases"]} if f.exists() else {}
    for ev in live_events(live_dir):
        if "release" in ev:
            by[ev["release"]["name"]] = ev["release"]
    return sorted(by.values(), key=lambda r: r["releaseDate"])


def sim_state(live_dir: Path = LIVE_DIR) -> dict | None:
    f = Path(live_dir) / "state.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def default_as_of(tickets_dir: Path = TICKETS_DIR, live_dir: Path = LIVE_DIR) -> datetime:
    """The views' 'now': the simulated clock when a feed is running, else the dataset's own date
    (data/tickets/meta.json), else the real time. Using the dataset date keeps scores from drifting."""
    state = sim_state(live_dir)
    if state and state.get("sim_now"):
        return datetime.fromisoformat(state["sim_now"])
    meta = Path(tickets_dir) / "meta.json"
    if meta.exists():
        return datetime.fromisoformat(json.loads(meta.read_text(encoding="utf-8"))["as_of"])
    return datetime.now(timezone.utc)


def load_source(source: str, d: Directory, tickets_dir: Path = TICKETS_DIR, live_dir: Path = LIVE_DIR) -> list[dict]:
    mapper = {"salesforce": from_salesforce, "jira": from_jira, "helpdesk": from_helpdesk}.get(source)
    if mapper is None:
        raise ValueError(f"unknown source {source!r}; use one of {SOURCES}")
    return [mapper(r, d) for r in native_records(source, tickets_dir, live_dir)]


def load_all(d: Directory | None = None, tickets_dir: Path = TICKETS_DIR, live_dir: Path = LIVE_DIR) -> list[dict]:
    d = d or Directory.load(tickets_dir=tickets_dir)
    tickets = [t for s in SOURCES for t in load_source(s, d, tickets_dir, live_dir)]
    by_uid = {t["uid"]: t for t in tickets}
    for t in tickets:                                    # make links two-way, so a chain is visible from any end
        for u in t["links"]:
            other = by_uid.get(u)
            if other is not None and t["uid"] not in other["links"]:
                other["links"].append(t["uid"])
    return sorted(tickets, key=lambda t: t["created_at"] or "")
