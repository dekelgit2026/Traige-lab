"""The action queue: seven small rule-based agents read the unified tickets and say what a person should do next.

Every action carries its evidence, the tickets behind it, an owner, a due window and a draft message. Nothing here
writes anywhere and nothing comes from a model (CLAUDE.md rules 1 and 8): a person reads, edits and sends.

Ranking (`score`, 0-100) is not the churn score. It orders the queue by four visible parts:
  urgency   today 50, this week 30, this month 12
  money     up to 35 points for the share of total ARR behind the action
  spread    3 points per customer, up to 15
  deadline  10 when a contract with open problems renews within 45 days
"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from .analytics import _component, _dt, _jaccard, _tokens, churn_risk, is_managed, owner_of, recurring_issues, shared_root_causes

AGENTS = {
    "renewal": ("Renewal guard", "Finds at-risk customers before their contract date"),
    "reopened": ("Fix checker", "Finds bugs marked fixed that customers still report"),
    "duplicate": ("Pattern matcher", "Finds the same problem reported separately by several customers"),
    "root_cause": ("Root cause finder", "Finds the one fix behind many repeat tickets"),
    "vendor": ("Vendor watch", "Finds outside providers hurting several customers"),
    "response": ("Response watch", "Finds tickets nobody has answered in time"),
    "hotspot": ("Trend radar", "Finds parts of the product getting worse"),
}
URGENCY = {"today": 50, "this_week": 30, "this_month": 12}
ENGINEERING = "Engineering lead"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _names(ids: list[str], accounts: dict[str, dict]) -> str:
    n = [accounts[i]["name"] for i in ids]
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " and " + n[-1]


def _act(kind: str, key: str, due: str, title: str, why: list[str], step: str, owner: str | None, uids: list[str], ids: list[str],
         accounts: dict[str, dict], draft_to: str, draft: str, deadline: bool = False) -> dict:
    ids = sorted(set(ids), key=lambda i: -(accounts[i].get("arr_usd") or 0))
    arr = sum(accounts[i].get("arr_usd") or 0 for i in ids)
    total = sum(a.get("arr_usd") or 0 for a in accounts.values()) or 1
    parts = {"urgency": URGENCY[due], "money": round(35 * min(1, arr / total * 2)), "spread": min(15, 3 * len(ids)), "deadline": 10 * deadline}
    return {"id": f"act-{hashlib.sha256(f'{kind}|{key}'.encode()).hexdigest()[:10]}", "agent": kind, "due": due, "title": title, "why": why,
            "step": step, "owner": owner or "Unassigned", "tickets": uids, "accounts": ids, "arr_usd": arr,
            "score": min(100, sum(parts.values())), "score_parts": parts, "draft": {"to": draft_to, "text": draft}}


def _renewal(tickets, accounts, as_of):
    for a in accounts.values():
        r = churn_risk(a, tickets, as_of)
        if not a.get("renewal_date"):
            continue
        days = (datetime.fromisoformat(a["renewal_date"]).replace(tzinfo=as_of.tzinfo) - as_of).days
        bad = [t for t in tickets if t["account_id"] == a["id"] and t["status"] != "resolved" and t["priority"] in ("P1", "P2")]
        gap = not is_managed(a) and 0 <= days <= 60 and bool(bad)
        if r["level"] == "low" and not gap:
            continue
        due = "today" if r["level"] == "high" or gap and days <= 30 else "this_week"
        when = f"{datetime.fromisoformat(a['renewal_date']):%b %d}"
        why = r["reasons"] + ([] if is_managed(a) else ["no customer success manager is watching this account"])
        yield _act("renewal", a["id"], due, f"Call {a['name']}" + (f" before the {when} renewal" if 0 <= days <= 90 else " and agree a recovery plan"),
                   why, f"Speak to the customer, own the open problems by name, and agree a date for the fix. Renewal is in {days} days.",
                   owner_of(a), [t["uid"] for t in bad], [a["id"]], accounts, a["name"],
                   f"Hello,\n\nI'm writing about the problems your team has reported to us recently. {_plural(len(bad), 'high-priority ticket')} "
                   f"{'is' if len(bad) == 1 else 'are'} still open, and I want to go through each one with you and agree on dates.\n\n"
                   f"Could we talk for 20 minutes this week?\n\n{owner_of(a)}", deadline=0 <= days <= 45)


def _reopened(tickets, accounts, as_of):
    by = {t["uid"]: t for t in tickets}
    for bug in tickets:
        if bug["source"] != "jira" or bug["status"] != "resolved" or not bug["resolved_at"]:
            continue
        linked = [by[u] for u in bug["links"] if u in by and by[u]["source"] != "jira" and by[u]["status"] != "resolved"]
        late = [t for t in linked if _dt(t["created_at"]) > _dt(bug["resolved_at"])]
        early = [t for t in linked if t not in late]
        if late:
            ids = sorted({t["account_id"] for t in late if t["account_id"]})
            fix = (bug.get("release") or {}).get("fix")
            yield _act("reopened", bug["uid"], "today", f"Reopen {bug['source_id']}: the fix did not hold",
                       [f"{bug['source_id']} was closed on {_dt(bug['resolved_at']):%b %d}" + (f" as fixed in {fix}" if fix else ""),
                        f"{_plural(len(late), 'new report')} since then, through {' and '.join(sorted({t['source'] for t in late}))}"]
                       + [f"{t['source_id']}: {t['title']}" for t in late],
                       "Reopen the bug, attach the new reports as evidence, and test with the customer's own data before closing it again.",
                       ENGINEERING, [bug["uid"]] + [t["uid"] for t in late], ids, accounts, "Engineering",
                       f"{bug['source_id']} ({bug['title']}) was closed on {_dt(bug['resolved_at']):%b %d}, but {_names(ids, accounts)} reported it again: "
                       f"{', '.join(t['source_id'] for t in late)}. Please reopen it and test with the customer's own data.")
        if early:
            ids = sorted({t["account_id"] for t in early if t["account_id"]})
            yield _act("reopened", bug["uid"] + "|tell", "this_week", f"Tell {_names(ids, accounts)} that {bug['source_id']} is fixed",
                       [f"{bug['source_id']} was closed on {_dt(bug['resolved_at']):%b %d}",
                        f"{', '.join(t['source_id'] for t in early)} still {'waits' if len(early) == 1 else 'wait'} for an answer"],
                       "Ask the customer to confirm the fix works, then close the ticket.", owner_of(accounts[ids[0]]) if ids else None,
                       [t["uid"] for t in early] + [bug["uid"]], ids, accounts, _names(ids, accounts),
                       f"Hello,\n\nThe problem you reported ({early[0]['title'].lower()}) is fixed. Could you check on your side and tell us if you still see it?")


def _duplicates(tickets, accounts, as_of):
    rows = [t for t in tickets if t["status"] != "resolved" and t["account_id"]]
    by = {t["uid"]: t for t in tickets}
    left = list(rows)
    while left:
        seed = left.pop(0)
        group = [seed] + [t for t in left if t["component"] == seed["component"] and _jaccard(_tokens(t["title"]), _tokens(seed["title"])) >= 0.5]
        left = [t for t in left if t not in group]
        ids = sorted({t["account_id"] for t in group})
        chain = {t["uid"] for t in _component(seed["uid"], by)}
        if len(ids) < 2 or all(t["uid"] in chain for t in group):
            continue
        bugs = [t for t in group if t["source"] == "jira"]
        orgs = {accounts[i].get("org_id") for i in ids}
        why = [f"{_plural(len(ids), 'customer')} opened {_plural(len(group), 'ticket')} about it: {_names(ids, accounts)}",
               "The tickets are not linked, so each one looks like a small problem"]
        if len(orgs) == 1:
            why.append(f"All of them belong to {accounts[ids[0]]['org_name']}")
        main = bugs[0]["source_id"] if bugs else None
        yield _act("duplicate", "|".join(sorted(t["uid"] for t in group)), "this_week", f"Link {len(group)} reports of one problem: {seed['title'].lower()}",
                   why, (f"Make {main} the main bug, link the others to it" if main else "Open one Jira bug, link every report to it")
                   + " and set its priority from the combined ARR.", ENGINEERING, [t["uid"] for t in group], ids, accounts, "Engineering",
                   f"{', '.join(t['source_id'] for t in group)} look like the same problem ({seed['title']}), reported by {_names(ids, accounts)}. "
                   f"Please link them{' under ' + main if main else ''} and plan one fix.")


def _root_causes(tickets, accounts, as_of):
    for a in accounts.values():
        for g in recurring_issues(tickets, account_id=a["id"], as_of=as_of):
            if g["count"] < 5 or not g["root_causes"] or not g["open"]:
                continue
            yield _act("root_cause", f"{a['id']}|{g['root_causes'][0]}", "this_week", f"Fix the cause of {g['count']} {a['name']} tickets: {g['root_causes'][0]}",
                       [f"'{g['issue']}' came back {g['count']} times in 90 days", f"{_plural(g['open'], 'ticket')} still open",
                        "Earlier tickets were closed one by one, and the problem returned"],
                       "Plan the underlying fix as one piece of work, and link every ticket to it.", ENGINEERING, g["ticket_uids"], [a["id"]], accounts, "Engineering",
                       f"{g['count']} tickets from {a['name']} in 90 days share one cause: {g['root_causes'][0]}. Closing them one by one has not worked. "
                       "Please plan the underlying fix and give us a date.")


def _vendors(tickets, accounts, as_of):
    by = {t["uid"]: t for t in tickets}
    for s in shared_root_causes(tickets, as_of=as_of):
        if s["kind"] != "third_party" or len(s["accounts"]) < 3:
            continue
        ts = [by[u] for u in s["ticket_uids"]]
        name = max({t["third_party"] for t in ts}, key=lambda n: sum(c.isupper() for c in n))
        still = sum(t["status"] != "resolved" for t in ts)
        yield _act("vendor", s["key"], "this_week" if still else "this_month", f"Raise repeated failures with {name}",
                   [f"{_plural(len(s['accounts']), 'customer')} affected in 30 days: {_names(s['accounts'], accounts)}",
                    f"{_plural(len(ts), 'ticket')}, {still} still open", "The cause is outside our product, so no release will fix it"],
                   f"Send {name} the ticket list, ask for a written cause, and add a retry or an alert on our side.", "Partner manager",
                   s["ticket_uids"], s["accounts"], accounts, name,
                   f"Hello,\n\nIn the last 30 days, delays on your side affected {len(s['accounts'])} of our customers ({len(ts)} tickets). "
                   "Please send us the cause and what will prevent it from happening again.")


def _responses(tickets, accounts, as_of, sla, is_top):
    from .ask import sla_breaches
    by: dict[str, list[dict]] = defaultdict(list)
    for r in sla_breaches(tickets, accounts, as_of, sla, is_top):
        a = accounts.get(r["ticket"].get("account_id"))
        if a:
            by[owner_of(a) or "Unassigned"].append(r)
    for owner, rows in by.items():
        ids = sorted({r["ticket"]["account_id"] for r in rows})
        yield _act("response", owner, "today", f"Answer {_plural(len(rows), 'overdue ticket')}",
                   [f"{r['ticket']['source_id']} ({r['ticket']['priority']}, {r['ticket']['account_name']}): waiting {_plural(int(r['age_h'] // 24), 'day')}, target {r['limit_h']} h"
                    for r in rows[:4]] + ([f"and {len(rows) - 4} more"] if len(rows) > 4 else []),
                   "Send a first response to each one, even if the fix is not ready.", owner, [r["ticket"]["uid"] for r in rows], ids, accounts, owner,
                   f"{_plural(len(rows), 'ticket')} from your accounts {'is' if len(rows) == 1 else 'are'} past the first-response target: "
                   f"{', '.join(r['ticket']['source_id'] for r in rows)}. Please answer today.")


def _hotspots(tickets, accounts, as_of, days=14, min_count=5, ratio=2.0):
    now, base = as_of - timedelta(days=days), as_of - timedelta(days=days * 7)
    recent = [t for t in tickets if t["component"] and t["account_id"] and now < _dt(t["created_at"]) <= as_of]
    before = Counter(t["component"] for t in tickets if t["component"] and base < _dt(t["created_at"]) <= now)
    for comp, n in Counter(t["component"] for t in recent).items():
        usual = before[comp] / 6
        if n < min_count or n < ratio * max(usual, 1):
            continue
        ts = [t for t in recent if t["component"] == comp]
        yield _act("hotspot", comp, "this_month", f"Look into {comp}: more tickets than usual",
                   [f"{n} tickets in the last {days} days; the usual number is {usual:.1f}", f"{_plural(len({t['account_id'] for t in ts}), 'customer')} affected",
                    f"{sum(t['status'] != 'resolved' for t in ts)} still open"],
                   "Check what changed in this area in the last two weeks before the tickets pile up.", ENGINEERING,
                   [t["uid"] for t in ts], [t["account_id"] for t in ts], accounts, "Engineering",
                   f"Tickets about {comp} are above normal: {n} in {days} days, against a usual {usual:.1f}. What changed in this area recently?")


def action_queue(tickets: list[dict], accounts: dict[str, dict], as_of: datetime, sla: dict | None = None, is_top=None) -> list[dict]:
    """Every action from every agent, most important first."""
    out = [a for f in (_renewal, _reopened, _duplicates, _root_causes, _vendors, _hotspots) for a in f(tickets, accounts, as_of)]
    if sla:
        out += _responses(tickets, accounts, as_of, sla, is_top)
    return sorted(out, key=lambda a: (-a["score"], a["title"]))


DUE_LABEL = {"today": "today", "this_week": "this week", "this_month": "this month"}


def digest_text(queue: list[dict], as_of: datetime, n: int = 5, scope: str = "") -> str:
    """The queue as a short Slack message. Plain text: the service escapes it before it goes out."""
    if not queue:
        return f"*Nothing needs action{scope} right now.*\n_As of {as_of:%b %d, %H:%M} UTC._"
    today = sum(a["due"] == "today" for a in queue)
    lines = [f"{i}. *{a['title']}* · {a['owner']} · {DUE_LABEL[a['due']]}\n    {a['why'][0]}" for i, a in enumerate(queue[:n], 1)]
    more = f"\n…and {len(queue) - n} more on the dashboard." if len(queue) > n else ""
    return (f"*{_plural(len(queue), 'action')} suggested{scope}, {today} for today*\n" + "\n".join(lines) + more
            + f"\n_Suggested by rules, not a model. Nothing was sent to a customer. As of {as_of:%b %d, %H:%M} UTC._")


def problem_map(tickets: list[dict], accounts: dict[str, dict], as_of: datetime, queue: list[dict] | None = None) -> list[dict]:
    """Every problem that spans several tickets, with its cause and customers: cause -> problem -> customer.
    Evidence that shares a ticket is one problem, for example a recurring issue and the release bug behind it."""
    by = {t["uid"]: t for t in tickets}
    queue = action_queue(tickets, accounts, as_of) if queue is None else queue
    seeds = [a["tickets"] for a in queue if a["agent"] in ("duplicate", "root_cause", "vendor")]
    for scope in [{"account_id": i} for i in accounts] + [{"org_id": o} for o in {a.get("org_id") for a in accounts.values()}]:
        seeds += [g["ticket_uids"] for g in recurring_issues(tickets, as_of=as_of, **scope)]
    for t in tickets:
        introduced = (t.get("release") or {}).get("introduced_in")
        chain = [x["uid"] for x in _component(t["uid"], by)] if t["source"] == "jira" and (introduced or t["links"]) else []
        if len(chain) > 1:
            seeds.append(chain)
    groups: list[set[str]] = []
    for s in map(set, seeds):
        for g in [g for g in groups if g & s]:
            groups.remove(g)
            s |= g
        groups.append(s)
    out = []
    for g in groups:
        ts = sorted((by[u] for u in g), key=lambda t: t["created_at"])
        ids = sorted({t["account_id"] for t in ts if t["account_id"]}, key=lambda i: -(accounts[i].get("arr_usd") or 0))
        still = sum(t["status"] != "resolved" for t in ts)
        rel = Counter(t["release"]["introduced_in"] for t in ts if t.get("release") and t["release"]["introduced_in"])
        party = Counter(t["third_party"] for t in ts if t.get("third_party"))
        why = Counter(t["root_cause"] for t in ts if t.get("root_cause"))
        if not ids or (len(ts) < 3 and not still):
            continue
        cause = (("release", rel.most_common(1)[0][0]) if rel else ("party", max(party, key=lambda n: sum(c.isupper() for c in n))) if party
                 else ("cause", why.most_common(1)[0][0]) if why else ("unknown", "Cause not found"))
        bugs = [t for t in ts if t["source"] == "jira"]
        fixes = [t["resolved_at"] for t in bugs if t["status"] == "resolved"]
        fixed = max(fixes) if fixes and len(fixes) == len(bugs) else None
        acts = [a["id"] for a in queue if set(a["tickets"]) & g and a["agent"] in ("reopened", "duplicate", "root_cause", "vendor")]
        out.append({"id": f"prb-{hashlib.sha256('|'.join(sorted(g)).encode()).hexdigest()[:10]}", "label": Counter(t["title"] for t in bugs + ts).most_common(1)[0][0], "tickets": [t["uid"] for t in ts],
                    "accounts": ids, "arr_usd": sum(accounts[i].get("arr_usd") or 0 for i in ids), "open": still, "cause": {"kind": cause[0], "label": cause[1]},
                    "first_seen": ts[0]["created_at"], "last_seen": ts[-1]["created_at"], "fixed_at": fixed,
                    "since_fix": sum(t["created_at"] > fixed for t in ts) if fixed else 0, "action": acts[0] if acts else None})
    return sorted(out, key=lambda p: (-(p["open"] > 0), -p["arr_usd"], p["id"]))
