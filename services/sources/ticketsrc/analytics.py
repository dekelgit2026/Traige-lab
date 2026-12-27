"""Account and organisation views over unified tickets: recurring issues, shared root
causes and an explainable churn-risk score.

Everything here is deterministic, so it can be tested and audited. Grouping recurring
issues uses word overlap as a baseline; `group_issues` takes an optional `labeler`
(for example an LLM call through the LiteLLM gateway) that names each ticket's
underlying issue, and then groups by that name instead. The churn score never comes
from a model: a model may group tickets, code decides the risk.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable

STOP = set("a an the and or of to for in on at is are was were be been it its this that with from after again "
           "our we us not can't cant won't wont keeps keep still same thing as before coming back by".split())
CHURN_WORDS = re.compile(r"\b(alternatives?|other vendors?|competitor|cancel\w*|won'?t renew|not renew\w*|"
                         r"switch(ing)? to|frustrat\w*|unacceptable|escalat\w* to (our )?(ceo|leadership))\b", re.I)

WEIGHTS = {  # churn score points; documented in docs/specs/unified-tickets.md
    "recurring_3": 25, "recurring_5": 35, "open_high_each": 10, "open_high_max": 30,
    "churn_language": 25, "renewal_soon": 15, "reopened_chain": 10,
    "org_same_issue": 35, "org_several_elevated": 10,
}
LEVELS = [(60, "high"), (35, "medium"), (0, "low")]


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def _tokens(text: str) -> frozenset[str]:
    return frozenset(w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOP and len(w) > 2)


def _jaccard(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def group_issues(tickets: Iterable[dict], labeler: Callable[[dict], str] | None = None,
                 threshold: float = 0.2) -> list[list[dict]]:
    """Groups tickets about the same underlying issue (within one account or org).

    Baseline: same component, and title words overlap (Jaccard >= threshold) with any
    ticket already in the group, or a shared resolved root cause. With `labeler`, tickets
    with the same returned label form a group."""
    tickets = list(tickets)
    if labeler:
        by: dict[str, list[dict]] = defaultdict(list)
        for t in tickets:
            by[labeler(t)].append(t)
        return sorted(by.values(), key=len, reverse=True)
    groups: list[list[dict]] = []
    for t in sorted(tickets, key=lambda x: x["created_at"] or ""):
        tok = _tokens(t["title"])
        for g in groups:
            if g[0]["component"] != t["component"]:
                continue
            same_cause = bool(t.get("root_cause")) and any(o.get("root_cause") == t["root_cause"] for o in g)
            if same_cause or any(_jaccard(tok, _tokens(o["title"])) >= threshold for o in g):
                g.append(t)
                break
        else:
            groups.append([t])
    return sorted(groups, key=len, reverse=True)


def recurring_issues(tickets: list[dict], account_id: str | None = None, org_id: str | None = None,
                     days: int = 90, min_count: int = 3, as_of: datetime | None = None,
                     labeler: Callable[[dict], str] | None = None) -> list[dict]:
    as_of = as_of or datetime.now(timezone.utc)
    since = as_of - timedelta(days=days)
    scope = [t for t in tickets if (not account_id or t["account_id"] == account_id)
             and (not org_id or t["org_id"] == org_id) and _dt(t["created_at"]) and _dt(t["created_at"]) >= since]
    out = []
    for g in group_issues(scope, labeler):
        if len(g) < min_count:
            continue
        causes = sorted({t["root_cause"] for t in g if t.get("root_cause")})
        out.append({
            "issue": g[0]["title"], "component": g[0]["component"], "count": len(g),
            "accounts": sorted({t["account_id"] for t in g if t["account_id"]}),
            "sources": sorted({t["source"] for t in g}),
            "open": sum(t["status"] != "resolved" for t in g),
            "root_causes": causes, "first_seen": g[0]["created_at"], "last_seen": g[-1]["created_at"],
            "ticket_uids": [t["uid"] for t in g],
        })
    return out


NOT_SYSTEMIC = {"user error", "how-to question", "configuration", "permission setup", "contact data"}


def shared_root_causes(tickets: list[dict], days: int = 30, min_accounts: int = 2,
                       as_of: datetime | None = None) -> list[dict]:
    """Third parties or root causes hitting several different accounts at once.

    A third party counts from `min_accounts` accounts in `days`; an internal root cause needs
    one more account within half the window, because ordinary causes repeat by chance."""
    as_of = as_of or datetime.now(timezone.utc)
    by: dict[tuple, list[dict]] = defaultdict(list)
    for t in tickets:
        created = _dt(t["created_at"])
        if not (created and t["account_id"]):
            continue
        if t.get("third_party") and created >= as_of - timedelta(days=days):
            by[("third_party", t["third_party"].lower())].append(t)
        elif t.get("root_cause") and t["root_cause"] not in NOT_SYSTEMIC and created >= as_of - timedelta(days=days / 2):
            by[("root_cause", t["root_cause"])].append(t)
    out = []
    for (kind, key), g in by.items():
        accs = sorted({t["account_id"] for t in g})
        if len(accs) >= min_accounts + (kind == "root_cause"):
            out.append({"kind": kind, "key": key, "accounts": accs, "count": len(g),
                        "ticket_uids": [t["uid"] for t in g]})
    return sorted(out, key=lambda x: (x["kind"] == "third_party", len(x["accounts"]), x["count"]), reverse=True)


def is_managed(account: dict) -> bool:
    """A managed account has a named customer success manager. Without one the account is pooled:
    only the account supervisor covers it (the same fallback the triage policy uses)."""
    return bool(account.get("csm"))


def owner_of(account: dict) -> str | None:
    return account.get("csm") or account.get("supervisor")


def churn_risk(account: dict, tickets: list[dict], as_of: datetime | None = None, days: int = 90) -> dict:
    """Explainable 0-100 churn score for one account, with the reasons behind it."""
    as_of = as_of or datetime.now(timezone.utc)
    since = as_of - timedelta(days=days)
    mine = [t for t in tickets if t["account_id"] == account["id"]]
    recent = [t for t in mine if _dt(t["created_at"]) and _dt(t["created_at"]) >= since]
    score, reasons = 0, []
    rec = recurring_issues(mine, days=days, min_count=3, as_of=as_of)
    if rec:
        top = rec[0]
        pts = WEIGHTS["recurring_5"] if top["count"] >= 5 else WEIGHTS["recurring_3"]
        score += pts
        reasons.append(f"recurring issue: '{top['issue']}' {top['count']} times in {days} days across "
                       f"{', '.join(top['sources'])}")
    open_high = [t for t in mine if t["status"] != "resolved" and t["priority"] in ("P1", "P2")]
    if open_high:
        score += min(WEIGHTS["open_high_each"] * len(open_high), WEIGHTS["open_high_max"])
        reasons.append(f"{len(open_high)} open P1/P2 tickets")
    churn_hits = [t for t in recent if CHURN_WORDS.search(f"{t['title']} {t['description']}")]
    if churn_hits:
        score += WEIGHTS["churn_language"]
        reasons.append(f"churn language in {len(churn_hits)} recent ticket(s)")
    renewal = account.get("renewal_date")
    if renewal and (rec or open_high):
        days_left = (datetime.fromisoformat(renewal).replace(tzinfo=timezone.utc) - as_of).days
        if 0 <= days_left <= 60:
            score += WEIGHTS["renewal_soon"]
            reasons.append(f"renewal in {days_left} days with open problems")
    chains = [t for t in mine if len(t["links"]) >= 2 and t["status"] != "resolved"]
    reopened = [t for t in mine if t["links"] and t["status"] != "resolved"
                and any(u.split(":")[0] != t["source"] for u in t["links"])]
    if chains or len(reopened) >= 2:
        score += WEIGHTS["reopened_chain"]
        reasons.append("issue reopened across systems")
    score = min(score, 100)
    level = next(name for cut, name in LEVELS if score >= cut)
    return {"account_id": account["id"], "account_name": account["name"], "org_id": account.get("org_id"),
            "score": score, "level": level, "reasons": reasons, "arr_usd": account.get("arr_usd"),
            "renewal_date": renewal, "open_tickets": sum(t["status"] != "resolved" for t in mine),
            "tickets_90d": len(recent), "managed": is_managed(account), "owner": owner_of(account)}


def org_risk(org_id: str, accounts: dict[str, dict], tickets: list[dict], as_of: datetime | None = None) -> dict:
    members = [a for a in accounts.values() if a.get("org_id") == org_id]
    per = [churn_risk(a, tickets, as_of) for a in members]
    score = max((p["score"] for p in per), default=0)
    elevated = [p for p in per if p["level"] != "low"]
    reasons = []
    if len(elevated) >= 2:
        score = min(score + WEIGHTS["org_several_elevated"], 100)
        reasons.append(f"{len(elevated)} accounts in the organisation at medium or high risk")
    shared = recurring_issues([t for t in tickets if t["org_id"] == org_id], days=90, min_count=3, as_of=as_of)
    cross = [r for r in shared if len(r["accounts"]) >= 2]
    if cross:
        score = min(score + WEIGHTS["org_same_issue"], 100)
        reasons.append(f"same issue across {len(cross[0]['accounts'])} accounts: '{cross[0]['issue']}'")
    level = next(name for cut, name in LEVELS if score >= cut)
    name = members[0].get("org_name") if members else org_id
    return {"org_id": org_id, "org_name": name, "score": score, "level": level, "reasons": reasons,
            "accounts": sorted(per, key=lambda p: p["score"], reverse=True),
            "arr_usd": sum(a.get("arr_usd") or 0 for a in members)}


def account_360(account: dict, tickets: list[dict], as_of: datetime | None = None) -> dict:
    mine = sorted((t for t in tickets if t["account_id"] == account["id"]), key=lambda t: t["created_at"] or "",
                  reverse=True)
    by_source = defaultdict(int)
    for t in mine:
        by_source[t["source"]] += 1
    return {"account": {**{k: account.get(k) for k in ("id", "name", "org_id", "org_name", "tier", "vip", "icp",
                                                      "arr_usd", "csm", "supervisor", "renewal_date")},
                        "managed": is_managed(account)},
            "risk": churn_risk(account, tickets, as_of),
            "by_source": dict(by_source),
            "recurring_issues": recurring_issues(mine, days=90, as_of=as_of),
            "open_tickets": [t for t in mine if t["status"] != "resolved"],
            "recent_tickets": mine[:15]}


def health_snapshot(accounts: dict[str, dict], tickets: list[dict], as_of: datetime | None = None) -> dict[str, dict]:
    """account_id -> {level, score, reasons}; what the triage policy reads."""
    return {aid: {k: v for k, v in churn_risk(a, tickets, as_of).items() if k in ("level", "score", "reasons")}
            for aid, a in accounts.items()}


# --- traceability: from one ticket to the customers behind it, and from a release to its bugs --------

def _component(uid: str, by_uid: dict[str, dict]) -> list[dict]:
    seen, todo = {uid}, [uid]
    while todo:
        for u in by_uid[todo.pop()]["links"]:
            if u in by_uid and u not in seen:
                seen.add(u)
                todo.append(u)
    return [by_uid[u] for u in sorted(seen, key=lambda u: by_uid[u]["created_at"] or "")]


def _customers(group: list[dict], accounts: dict[str, dict]) -> list[dict]:
    by: dict[str, list[dict]] = defaultdict(list)
    for t in group:
        if t["account_id"]:
            by[t["account_id"]].append(t)
    out = []
    for aid, ts in by.items():
        a = accounts.get(aid, {})
        out.append({"account_id": aid, "name": a.get("name", aid), "org_name": a.get("org_name"), "tier": a.get("tier"),
                    "arr_usd": a.get("arr_usd"), "managed": is_managed(a), "owner": owner_of(a),
                    "reports": [{"uid": t["uid"], "source": t["source"], "source_id": t["source_id"], "title": t["title"],
                                 "status": t["status"], "priority": t["priority"], "created_at": t["created_at"]}
                                for t in ts]})
    return sorted(out, key=lambda c: (-(c["arr_usd"] or 0), c["account_id"]))


def ticket_reach(tickets: list[dict], accounts: dict[str, dict], uid: str) -> dict | None:
    """The customers connected to one ticket through links (Salesforce case, helpdesk ticket, Jira duplicate),
    with how each one reported it and the state of every report."""
    by_uid = {t["uid"]: t for t in tickets}
    if uid not in by_uid:
        return None
    group = _component(uid, by_uid)
    customers = _customers(group, accounts)
    by_source = {s: sum(t["source"] == s for t in group) for s in ("salesforce", "jira", "helpdesk")}
    return {"uid": uid, "ticket": by_uid[uid], "customers": customers, "customer_count": len(customers),
            "report_count": len(group), "open_reports": sum(t["status"] != "resolved" for t in group),
            "by_source": by_source, "arr_usd": sum(c["arr_usd"] or 0 for c in customers)}


def release_impact(tickets: list[dict], accounts: dict[str, dict], releases: list[dict] | None = None) -> list[dict]:
    """For each release that introduced bugs: those bugs, the customers behind them, and what is still open.
    This is what a fix release would close."""
    by_uid = {t["uid"]: t for t in tickets}
    meta = {r["name"]: r for r in releases or []}
    names = sorted({(t.get("release") or {}).get("introduced_in") for t in tickets} - {None},
                   key=lambda n: (meta.get(n, {}).get("releaseDate") or n))
    out = []
    for name in names:
        bugs = [t for t in tickets if t["source"] == "jira" and (t["release"] or {}).get("introduced_in") == name]
        group = {u: by_uid[u] for b in bugs for u in (x["uid"] for x in _component(b["uid"], by_uid))}
        customers = _customers(list(group.values()), accounts)
        epics = sorted({b["epic"]["name"] for b in bugs if b.get("epic")})
        out.append({"release": name, "released_on": meta.get(name, {}).get("releaseDate"),
                    "feature": meta.get(name, {}).get("feature"), "epics": epics,
                    "bugs": [{"uid": b["uid"], "key": b["source_id"], "title": b["title"], "status": b["status"],
                              "fix_release": (b["release"] or {}).get("fix"), "account_id": b["account_id"]} for b in bugs],
                    "bug_count": len(bugs), "open_bugs": sum(b["status"] != "resolved" for b in bugs),
                    "customers": [{k: c[k] for k in ("account_id", "name", "arr_usd", "managed", "owner")} for c in customers],
                    "customer_count": len(customers), "report_count": len(group),
                    "open_reports": sum(t["status"] != "resolved" for t in group.values()),
                    "arr_usd": sum(c["arr_usd"] or 0 for c in customers)})
    return out
