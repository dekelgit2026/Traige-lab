"""Builds gui/accounts.html, the reference Account 360 dashboard, from the unified tickets.

    python scripts/build_account_dashboard.py
    python scripts/build_account_dashboard.py --watch 15   # rebuild every 15 s; the page reloads itself

It also writes gui/demo.html: the same dashboard as one file that opens without Docker or a server.

When a feed from scripts/simulate_events.py exists, the dashboard shows it and uses its simulated clock.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "sources"))

import ticketsrc as T  # noqa: E402
from ticketsrc import adapters as A  # noqa: E402


def rules() -> tuple[dict | None, object]:
    """The response targets and the top-account rule from config/policy.yaml, or (None, None) without a triage policy."""
    try:
        import yaml
        policy = yaml.safe_load((ROOT / "config" / "policy.yaml").read_text(encoding="utf-8"))
        sys.path.insert(0, str(ROOT / "services" / "triage"))
        from app.policy import tier_matches
        return policy["sla_hours"], lambda a: bool(tier_matches(a, policy))
    except (ImportError, FileNotFoundError, KeyError):
        return None, None


def sla_status(tickets: list[dict], accounts: dict, as_of, sla: dict | None, is_top) -> dict | None:
    """Tickets nobody has started that are past the first-response target in config/policy.yaml. The same function
    answers the Slack bot, so both always agree. None in a copy that has no triage policy."""
    from ticketsrc.ask import sla_breaches
    if not sla:
        return None
    rows = sla_breaches(tickets, accounts, as_of, sla, is_top)
    return {r["ticket"]["uid"]: {"over_h": round(r["over_h"], 1), "limit_h": r["limit_h"]} for r in rows}


def architecture() -> dict:
    """The Architecture tab: the real n8n workflow files, joined with the explanations in gui/architecture.json.
    A step without an explanation, or an example that takes a path n8n does not have, stops the build."""
    arch = json.loads((ROOT / "gui" / "architecture.json").read_text(encoding="utf-8"))
    lights = [("Slack", ["slack"]), ("Gmail", ["gmail"]), ("Jira", ["jira"]), ("SF:", ["salesforce"]), ("PagerDuty", ["pager"]),
              ("Twilio", ["pager"]), ("From LangSmith", ["langsmith"]), ("Service: intake", ["guard", "model", "rules", "db", "langsmith"]),
              ("Service: action queue", ["rules", "dash"]), ("Service: ask", ["rules", "langsmith"]),
              ("Service: record failure", ["langsmith"]), ("Service", ["db"]), ("Done", ["db"]), ("Report failure", ["db"])]

    def kind(n: dict) -> str:
        t = n["type"].split(".")[-1]
        if t.endswith("Trigger") or t == "webhook":
            return "start"
        if n["name"].startswith(("Service", "Done", "Report failure")):
            return "service"
        if n["name"] == "Slack: approve or reject":
            return "person"
        return {"if": "check", "switch": "check", "executeWorkflow": "handoff", "set": "prep", "code": "prep",
                "splitOut": "prep"}.get(t, "outside")

    for path in sorted((ROOT / "n8n" / "workflows").glob("*.json")):
        raw, w = json.loads(path.read_text(encoding="utf-8")), arch["workflows"][path.name[:2]]
        xs = {x: i for i, x in enumerate(sorted({n["position"][0] for n in raw["nodes"]}))}
        ys, y, before = {}, 14.0, None
        for v in sorted({n["position"][1] for n in raw["nodes"]}):       # n8n's own layout, with the gaps evened out
            y += 0 if before is None else min(v - before, 120) / 120 * 92
            ys[v], before = round(y), v
        nodes = []
        for n in raw["nodes"]:
            name = n["name"]
            text = w["nodes"].get(name) or arch["defaults"].get(name.strip()) or (arch["defaults"]["Done"] if name.startswith("Done:") else None)
            if not text:
                raise SystemExit(f"gui/architecture.json does not explain '{name}' in {path.name}")
            parts = next((p for start, p in lights if name.startswith(start)), [])
            if name in ("Slack: question", "Slack: intake channel", "Slack: approve or reject"):
                parts = [*parts, "tunnel"]
            nodes.append({"name": name, "kind": kind(n), "x": xs[n["position"][0]] * 132 + 8, "y": ys[n["position"][1]],
                          "text": text, "parts": ["n8n", *parts] + (["worker"] if not parts else [])})
        edges = [[a, t["node"]] for a, c in raw["connections"].items() for out in c.get("main", []) for t in out or []]
        for r in w["routes"]:
            names = [s[0] for s in r["steps"]]
            for pair in zip(names, names[1:]):
                if list(pair) not in edges:
                    raise SystemExit(f"{path.name}, '{r['name']}': n8n has no connection {pair[0]} -> {pair[1]}")
        w.update(nodes=nodes, edges=edges)
    arch.pop("defaults")
    return arch


def main(refresh: int = 0) -> None:
    as_of = A.default_as_of()                 # the simulated clock if a feed is running, else the dataset's own date
    d = T.Directory.load()
    tickets = T.load_all(d)
    accounts = []
    for a in d.accounts.values():
        accounts.append({**{k: a.get(k) for k in ("id", "name", "org_id", "org_name", "tier", "arr_usd", "csm",
                                                  "supervisor", "renewal_date")},
                         "risk": T.churn_risk(a, tickets, as_of),
                         "recurring": T.recurring_issues(tickets, account_id=a["id"], as_of=as_of)})
    orgs = []
    for org_id in sorted({a["org_id"] for a in d.accounts.values()}):
        o = T.org_risk(org_id, d.accounts, tickets, as_of)
        o["recurring"] = [r for r in T.recurring_issues(tickets, org_id=org_id, as_of=as_of) if len(r["accounts"]) >= 2]
        orgs.append(o)
    by_uid = {t["uid"]: t for t in tickets}

    def label(s: dict) -> str:   # the third party's own spelling, e.g. PayBridge, not paybridge
        if s["kind"] != "third_party":
            return s["key"]
        names = {by_uid[u]["third_party"] for u in s["ticket_uids"] if by_uid[u].get("third_party")}
        return max(names, key=lambda n: sum(c.isupper() for c in n))

    shared = [{**s, "label": label(s)} for s in T.shared_root_causes(tickets, as_of=as_of)]
    releases = A.releases()
    accts = {a["id"]: a for a in d.accounts.values()}
    reach = {t["uid"]: r for t in tickets if t["source"] == "jira" for r in [T.ticket_reach(tickets, accts, t["uid"])]}
    for r in reach.values():                       # the ticket itself is already in the ticket list
        r.pop("ticket")
    state, feed = A.sim_state(), A.live_events()
    steps: dict[str, dict] = {}
    for ev in feed:                            # one line per step of the story, newest last
        e = ev["event"]
        steps.setdefault(e["summary"], {"at": e["at"], "summary": e["summary"], "tickets": []})["tickets"].append(e["id"])
    live = {"sim_now": state["sim_now"], "step": state["next_step"], "total_steps": state["total_steps"],
            "events": len(feed), "recent": list(steps.values())[-6:][::-1]} if state else None
    sla, is_top = rules()
    queue = T.action_queue(tickets, d.accounts, as_of, sla, is_top)
    data = {"as_of": as_of.isoformat(), "live": live, "accounts": accounts, "orgs": orgs, "shared": shared, "tickets": tickets,
            "releases": releases, "release_impact": T.release_impact(tickets, accts, releases), "reach": reach,
            "sla": sla_status(tickets, d.accounts, as_of, sla, is_top), "actions": queue,
            "agents": {k: {"name": n, "does": w} for k, (n, w) in T.AGENTS.items()}, "problems": T.problem_map(tickets, d.accounts, as_of, queue), "arch": architecture()}
    pack = lambda x: json.dumps(x, separators=(",", ":")).replace("</", "<\\/")      # noqa: E731
    blob = pack(data)
    native = {f"{s}:{r[A._BASE[s][2]]}": r for s in A.SOURCES for r in A.native_records(s)}      # each ticket as its own system stores it
    page = (ROOT / "gui" / "record_template.html").read_text(encoding="utf-8")
    record = page.replace("__DATA__", pack(native))
    (ROOT / "gui" / "record.html").write_text(record, encoding="utf-8")
    tpl = (ROOT / "gui" / "accounts_template.html").read_text(encoding="utf-8")
    meta = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    (ROOT / "gui" / "accounts.html").write_text(tpl.replace("<!--__REFRESH__-->", meta).replace("__DATA__", blob), encoding="utf-8")
    (ROOT / "gui" / "demo.html").write_text(tpl.replace("<!--__REFRESH__-->", "").replace("__DATA__", pack({**data, "demo": record})), encoding="utf-8")
    print(f"wrote gui/accounts.html: {len(accounts)} accounts, {len(orgs)} organisations, {len(tickets)} tickets"
          + (f", live feed at step {live['step']} of {live['total_steps']}" if live else ""), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--watch", type=int, metavar="SECONDS", help="rebuild every N seconds and make the page reload itself")
    a = ap.parse_args()
    if not a.watch:
        main()
    else:
        while True:
            main(a.watch)
            time.sleep(a.watch)
