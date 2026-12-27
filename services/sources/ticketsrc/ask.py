"""Plain-language questions about the unified tickets, answered by code.

"How many open tickets do we have?" is a counting question. Counting is code's job, so this module matches the
question to one of a small set of read-only intents and computes the answer from the unified tickets. No model is
involved, nothing is written, and the same question always gives the same answer. A model could later translate free
text into one of these intents; it would still never do the counting (CLAUDE.md rules 8 and 9).

    answer("how many tickets were resolved in the past 24 hours?", tickets, accounts, as_of)
    -> {"intent": "resolved_recent", "text": "...Slack text...", "data": {...}}
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from .analytics import churn_risk, release_impact, ticket_reach

PRIORITY_NAMES = {"P1": "critical", "P2": "high", "P3": "medium", "P4": "low"}
SOURCE_NAMES = {"salesforce": "Salesforce cases", "jira": "Jira bugs", "helpdesk": "helpdesk tickets"}
MAX_QUESTION = 500
INTENTS = ("open_count", "resolved_recent", "new_recent", "by_priority", "by_source", "churn", "release", "sla",
           "top_accounts", "oldest", "by_component", "resolution_time", "list_tickets", "actions", "help")
# Chosen by code only, never by the optional model router: "ticket" (an id was typed), "unknown_customer", "thanks".
FILTERED = ("open_count", "resolved_recent", "new_recent", "by_priority", "by_source", "sla", "top_accounts", "oldest",
            "by_component", "resolution_time", "list_tickets")

HELP = ("I answer questions about the tickets in Salesforce, Jira and the helpdesk. Try:\n"
        "• what should we do today?\n"
        "• how many tickets are open?\n"
        "• how many were resolved in the past 24 hours (or 7 days)?\n"
        "• how many low, medium and high priority tickets do we have?\n"
        "• which accounts are at risk of churning?\n"
        "• which tickets come from Jira, Salesforce or the helpdesk?\n"
        "• which release caused the most bugs?\n"
        "• how many open tickets are past their SLA?\n"
        "• which customers have the most open tickets?\n"
        "• what are the oldest open tickets?\n"
        "• what is the average resolution time?\n"
        "• which part of the product has the most open tickets?\n"
        "• what is the status of SUP-105?\n"
        "Add a customer, a system or a priority to narrow it: _list the open P2 tickets for Atlas Manufacturing_.")


def _dt(s: str | None) -> datetime | None:
    if not s:
        return None
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _window(q: str) -> tuple[timedelta, str]:
    """'past 24 hours', 'last 7 days', 'this week', 'today' -> (length, label). 'yesterday' is handled by _period."""
    m = re.search(r"(\d+)\s*(hour|hr|h|day|d|week|w)s?\b", q)
    if m:
        n, unit = max(1, min(int(m.group(1)[:6]), 3650)), m.group(2)      # a silly number must not overflow the date
        if unit.startswith(("h")):
            return timedelta(hours=n), f"the past {n} hour{'s' * (n != 1)}"
        if unit.startswith("w"):
            return timedelta(weeks=n), f"the past {n} week{'s' * (n != 1)}"
        return timedelta(days=n), f"the past {n} day{'s' * (n != 1)}"
    if "week" in q:
        return timedelta(days=7), "the past 7 days"
    if "today" in q:
        return timedelta(hours=24), "the past 24 hours"
    if "month" in q:
        return timedelta(days=30), "the past 30 days"
    return timedelta(hours=24), "the past 24 hours"


def _period(q: str, as_of: datetime) -> tuple[datetime, datetime, str]:
    if "yesterday" in q:
        midnight = as_of.replace(hour=0, minute=0, second=0, microsecond=0)
        return midnight - timedelta(days=1), midnight - timedelta(microseconds=1), f"yesterday ({midnight - timedelta(days=1):%b %d})"
    span, label = _window(q)
    return as_of - span, as_of, label


# ---- what the question is about: a customer, a system, a priority, a status ----------------------------------------
_PRIORITY_WORDS = {"P1": r"p1|critical", "P2": r"p2|high", "P3": r"p3|medium|med", "P4": r"p4|low"}
_SOURCE_WORDS = {"jira": r"jira", "salesforce": r"salesforce|sfdc", "helpdesk": r"help ?desk"}
_NOT_A_NAME = set("""i we us you me my our the a an all any each every this that these those last past next open new resolved closed high low
medium critical urgent ticket tickets bug bugs issue issues case cases customer customers account accounts priority severity sla jira
salesforce helpdesk slack release version today yesterday week weeks month day days hours hour p1 p2 p3 p4 csm arr which what how who
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september october november
december login dashboard export billing api notifications reports mobile integrations system systems support engineering""".split())


def _filters(question: str, q: str, accounts: dict[str, dict]) -> dict:
    """Who and what the question names. `unknown` is a capitalised name that matches no customer."""
    ids, orgs = [], sorted({a["org_id"]: a["org_name"] for a in accounts.values() if a.get("org_id")}.items())
    label = None
    for oid, name in orgs:                                         # "Atlas Holdings" means every account in the group
        members = [i for i, a in accounts.items() if a.get("org_id") == oid]
        if name and name.lower() in q and not any(accounts[i]["name"].lower() in q for i in members):
            ids, label = members, name
    if not ids:
        ids = [i for i, a in accounts.items() if a["name"].lower() in q]
        if not ids:
            ids = [i for i, a in accounts.items() if re.search(rf"\b{re.escape(a['name'].split()[0].lower())}\b", q)]
        label = " and ".join(accounts[i]["name"] for i in ids) or None
    unknown = None
    if not ids:
        for m in re.finditer(r"\b(?:does|do|did|has|have|for|from|at|with|about|of|is)\s+([A-Z][\w'-]*(?:\s+(?:&\s+)?[A-Z][\w'-]*){0,3})", question):
            words = [w for w in re.findall(r"[\w'-]+", m.group(1).lower())]
            if not any(w.removesuffix("'s") in _NOT_A_NAME for w in words):
                unknown = m.group(1)[:40]
                break
    pri = [p for p, w in _PRIORITY_WORDS.items() if re.search(rf"\b(?:{w})\b", q)]
    src = [s for s, w in _SOURCE_WORDS.items() if re.search(rf"\b(?:{w})\b", q)]
    if not src and re.search(r"\bbugs?\b", q):
        src = ["jira"]
    status = "in_progress" if "in progress" in q else "open" if re.search(r"\b(?:not started|unstarted|untouched|waiting)\b", q) else None
    # Naming three priorities or systems asks for a comparison, not a filter.
    return {"accounts": ids, "label": label, "unknown": unknown, "priority": pri if len(pri) < 3 else [],
            "source": src if len(src) == 1 else [], "status": status}


def _scope(f: dict) -> str:
    parts = [f"for {f['label']}"] if f["label"] else []
    parts += [f"in {SOURCE_NAMES[s].split()[0]}" for s in f["source"]]
    if f["priority"]:
        parts.append("at " + " or ".join(f["priority"]))
    return (" " + ", ".join(parts)) if parts else ""


def _narrow(tickets: list[dict], f: dict) -> list[dict]:
    return [t for t in tickets if (not f["accounts"] or t.get("account_id") in f["accounts"])
            and (not f["source"] or t["source"] in f["source"]) and (not f["priority"] or t["priority"] in f["priority"])]


def _n(n: int, one: str = "ticket is", many: str = "tickets are") -> str:
    return f"{n if n else 'No'} {one if n == 1 else many}"


def _line(t: dict, as_of: datetime) -> str:
    when = _dt(t["created_at"])
    age = f", {_age((as_of - when).total_seconds() / 3600)} old" if when and t["status"] != "resolved" else ""
    return (f"• {SOURCE_NAMES[t['source']].split()[0]} {t['source_id']} ({t['priority']}, {t.get('account_name') or 'no account'}): "
            f"{t['title']} · {t['status'].replace('_', ' ')}{age}")


def _find_ticket(q: str, tickets: list[dict]) -> tuple[dict | None, str | None]:
    """The ticket whose id is in the question, or the id-like text that matches nothing."""
    ids = {t["source_id"].lower(): t for t in tickets}
    for w in re.findall(r"[a-z0-9-]{5,}", q):
        if w in ids:
            return ids[w], None
    m = re.search(r"\b(?:sup|hd|kan)-\d+\b|\b500[a-z0-9]{12,15}\b", q)
    return None, m.group(0).upper() if m else None


def _open(tickets: list[dict]) -> list[dict]:
    return [t for t in tickets if t["status"] != "resolved"]


def _by_priority(rows: list[dict]) -> str:
    c = Counter(t["priority"] for t in rows)
    return ", ".join(f"{c.get(p, 0)} {PRIORITY_NAMES[p]} ({p})" for p in PRIORITY_NAMES)


def _intent(q: str) -> str:
    has = lambda *w: any(re.search(rf"\b{x}", q) for x in w)      # noqa: E731
    if re.fullmatch(r"(?:ok |great |cool |perfect |many )*(?:thanks|thank you|thx|toda)\b.{0,20}", q):
        return "thanks"
    if has(r"(?:should|can|must|do) (?:i|we)\b.*\b(?:do|focus|work on|start|tackle|handle|fix|first|next|prioriti[sz]e)", r"next (?:steps?|actions?)", "action",
           "recommend", "suggest", r"to-?dos?\b", r"focus on", "needs? (?:my |our )?attention", "insight", "playbook", r"(?:daily |today'?s? )(?:plan|brief)"):
        return "actions"
    if has("resolution time", r"time to (?:resolve|resolution|fix|close)", r"how (?:long|fast|quick\w*)\b.*\b(?:resolv|fix|clos|solv)", "mttr"):
        return "resolution_time"
    if has(r"sla\b", "slas", "breach", "overdue", "exceed", "past due", "violat", "missed", "missing", r"late\b", "service level", r"respon\w* target", "deadline"):
        return "sla"
    if has("oldest", "longest open", "longest waiting", "waiting the longest", "been open the longest"):
        return "oldest"
    if has("component", "feature area", "product area", "module", "part of the product", "area of the product"):
        return "by_component"
    if has("churn", "at risk", "risk", "retention", "renewal"):
        return "churn"
    if has("most", "top", "busiest", "highest number", "biggest") and has("customer", "account", "client", "compan"):
        return "top_accounts"
    if has("release", "version", "regression", "root cause"):
        return "release"
    if re.search(r"(?:\bnot|n't|\bnever|\byet to be|\bstill to be)\s+(?:yet\s+)?(?:been\s+|be\s+)?(?:resolved|closed|solved|fixed|done|finished)", q):
        return "open_count"
    if has("resolved", "closed", "solved", "fix", "done", "finished"):
        return "resolved_recent"
    if has("new", "opened", "created", "arrived", "came in", "received") and has("hour", "day", "week", "today", "yesterday", "month", r"\d"):
        return "new_recent"
    if has("priority", "severity", "p1", "p2", "p3", "p4", "critical", "urgent", "low", "medium", "high"):
        return "by_priority"
    if has("jira", "salesforce", "helpdesk", "source", "system", "where", "bugs"):
        return "by_source"
    if has("open", "pending", "backlog", "outstanding", "unresolved", "in progress", "how many", "total", "tickets"):
        return "open_count"
    return "help"


def _age(h: float) -> str:
    return f"{int(h // 24)}d {int(h % 24)}h" if h >= 24 else f"{int(h)}h"


def sla_breaches(tickets: list[dict], accounts: dict[str, dict], as_of: datetime, sla: dict, is_top=None) -> list[dict]:
    """Open tickets nobody has started, older than the first-response target in config/policy.yaml (sla_hours).
    A ticket already in progress counts as answered: the unified ticket has no first-response timestamp."""
    out = []
    for t in _open(tickets):
        created = _dt(t["created_at"])
        if t["status"] != "open" or not created:
            continue
        top = bool(is_top and is_top(accounts.get(t.get("account_id"))))
        limit = (sla["first_response_top_account"] if top else sla["first_response"]).get(t["priority"])
        age = (as_of - created).total_seconds() / 3600
        if limit is not None and age > limit:
            out.append({"ticket": t, "age_h": age, "limit_h": limit, "over_h": age - limit, "top": top})
    return sorted(out, key=lambda r: -r["over_h"])


def _ticket_card(t: dict, tickets: list[dict], accounts: dict[str, dict], as_of: datetime, stamp: str) -> dict:
    a = accounts.get(t.get("account_id")) or {}
    opened, closed = _dt(t["created_at"]), _dt(t["resolved_at"])
    when = (f"resolved {closed:%b %d}, after {_age((closed - opened).total_seconds() / 3600)}" if closed and opened
            else f"open for {_age((as_of - opened).total_seconds() / 3600)}" if opened else "")
    lines = [f"*{SOURCE_NAMES[t['source']].split()[0]} {t['source_id']}: {t['title']}*",
             f"{t['status'].replace('_', ' ').capitalize()} · {PRIORITY_NAMES[t['priority']]} ({t['priority']}) · {when}",
             f"Customer: {t.get('account_name') or 'not matched'}" + (f" · covered by {a.get('csm') or a.get('supervisor')}" if a else "")]
    rel = t.get("release") or {}
    if rel.get("introduced_in") or rel.get("fix"):
        lines.append(f"Introduced in {rel.get('introduced_in') or 'an unknown release'} · fix: {rel.get('fix') or 'not scheduled'}")
    reach = ticket_reach(tickets, accounts, t["uid"])
    if reach and reach["report_count"] > 1:
        lines.append(f"Linked: {reach['report_count']} reports from {reach['customer_count']} customer{'s' * (reach['customer_count'] != 1)} "
                     f"({', '.join(c['name'] for c in reach['customers'])}), {reach['open_reports']} still open")
    return {"intent": "ticket", "text": "\n".join(lines) + "\n" + stamp, "data": {"ticket": t["uid"], "status": t["status"]}}


def answer(question: str, tickets: list[dict], accounts: dict[str, dict], as_of: datetime,
           releases: list[dict] | None = None, sla: dict | None = None, is_top=None, router=None) -> dict:
    """Never raises on odd input: an unknown question gets the list of questions it can answer."""
    q = " ".join((question or "").lower().split())[:MAX_QUESTION]
    q = re.sub(r"<@[^>]+>", "", q).strip()                       # a leading Slack mention
    raw = re.sub(r"<@[^>]+>", "", (question or "")[:MAX_QUESTION])
    as_of = as_of if as_of.tzinfo else as_of.replace(tzinfo=timezone.utc)
    stamp = f"_As of {as_of:%b %d, %H:%M} UTC._"

    hit, missing = _find_ticket(q, tickets)
    if hit:
        return _ticket_card(hit, tickets, accounts, as_of, stamp)
    if missing:
        return {"intent": "ticket", "text": f"I can't find a ticket with the id {missing} in Salesforce, Jira or the helpdesk data.\n{stamp}",
                "data": {"ticket": None}}

    intent = _intent(q)
    if router and intent != "thanks":                                  # optional: a model may only PICK the question type; code still counts
        try:
            picked = router(q)
        except Exception:
            picked = None
        if picked in INTENTS:
            intent = picked
    f = _filters(raw, q, accounts)
    if f["unknown"] and intent not in ("help", "thanks"):          # answering for everyone would look right and be wrong
        names = {a["name"].split()[0].lower(): a["name"] for a in accounts.values()} | {a["name"].lower(): a["name"] for a in accounts.values()}
        close = difflib.get_close_matches(f["unknown"].lower(), list(names), n=1, cutoff=0.7)
        hint = f"Did you mean *{names[close[0]]}*?" if close else "Customers I know: " + ", ".join(sorted(a["name"] for a in accounts.values())) + "."
        return {"intent": "unknown_customer", "text": f"I don't have a customer called \"{f['unknown']}\". {hint}", "data": {}}
    scope = ""
    if intent in FILTERED:
        tickets, scope = _narrow(tickets, f), _scope(f)
        if intent in ("open_count", "by_priority", "by_source"):
            if re.search(r"\b(?:list|show|give me|name them|which ones)\b", q):
                intent = "list_tickets"

    if intent == "thanks":
        return {"intent": intent, "text": "You're welcome. Ask me anything else about the tickets, or say *help* for examples.", "data": {}}

    if intent == "actions":
        from .insights import action_queue, digest_text
        queue = [a for a in action_queue(tickets, accounts, as_of, sla, is_top) if not f["accounts"] or set(a["accounts"]) & set(f["accounts"])]
        if "today" in q and any(a["due"] == "today" for a in queue):
            queue = [a for a in queue if a["due"] == "today"]
        return {"intent": intent, "text": digest_text(queue, as_of, scope=f" for {f['label']}" if f["label"] else ""),
                "data": {"count": len(queue), "actions": [a["id"] for a in queue[:5]]}}

    if intent == "list_tickets":
        rows = [t for t in _open(tickets) if not f["status"] or t["status"] == f["status"]]
        rows.sort(key=lambda t: (t["priority"], t["created_at"] or ""))
        more = f"\n…and {len(rows) - 10} more." if len(rows) > 10 else ""
        state = {"in_progress": "in progress", "open": "not started"}.get(f["status"], "open")
        return {"intent": intent, "text": f"*{_n(len(rows))} {state}{scope}.*\n" + "\n".join(_line(t, as_of) for t in rows[:10]) + more + "\n" + stamp,
                "data": {"count": len(rows), "tickets": [t["uid"] for t in rows[:10]]}}

    if intent == "by_component":
        o = _open(tickets)
        opened, ever = Counter(t["component"] or "other" for t in o), Counter(t["component"] or "other" for t in tickets)
        lines = [f"• *{c}:* {n} open, {ever[c]} in total" for c, n in sorted(opened.items(), key=lambda x: (-x[1], -ever[x[0]]))[:6]]
        return {"intent": intent, "text": f"*Open tickets by part of the product{scope}*\n" + ("\n".join(lines) or "Nothing is open.") + "\n" + stamp,
                "data": {"open": dict(opened)}}

    if intent == "resolution_time":
        given = re.search(r"\d+\s*(?:h|d|w)|week|today|month|yesterday", q)
        start, end, label = _period(q, as_of) if given else (as_of - timedelta(days=90), as_of, "the past 90 days")
        done = [(t, (_dt(t["resolved_at"]) - _dt(t["created_at"])).total_seconds() / 3600) for t in tickets
                if _dt(t["resolved_at"]) and _dt(t["created_at"]) and start <= _dt(t["resolved_at"]) <= end]
        if not done:
            return {"intent": intent, "text": f"No tickets were resolved{scope} in {label}, so there is no resolution time to report.\n{stamp}", "data": {"count": 0}}
        hours = [h for _, h in done]
        mid = lambda xs: (sorted(xs)[(len(xs) - 1) // 2] + sorted(xs)[len(xs) // 2]) / 2      # noqa: E731
        lines = [f"• {SOURCE_NAMES[s]}: {_age(mid(xs))} ({len(xs)})" for s in SOURCE_NAMES if (xs := [h for t, h in done if t["source"] == s])]
        return {"intent": intent, "text": f"*Half of the tickets resolved{scope} in {label} took {_age(mid(hours))} or less* "
                f"(average {_age(sum(hours) / len(hours))}, {len(done)} tickets).\nMiddle value by system:\n" + "\n".join(lines) + "\n" + stamp,
                "data": {"count": len(done), "median_h": round(mid(hours), 1), "mean_h": round(sum(hours) / len(hours), 1)}}

    if intent == "sla":
        if not sla:
            return {"intent": intent, "text": "SLA targets are not configured, so I cannot tell which tickets are past them.", "data": {}}
        rows = sla_breaches(tickets, accounts, as_of, sla, is_top)
        waiting = [t for t in _open(tickets) if t["status"] == "open"]
        if not rows:
            return {"intent": intent, "text": f"*No open ticket{scope} is past its first-response SLA.* ({len(waiting)} not started yet.)\n{stamp}",
                    "data": {"breached": 0}}
        pr = Counter(r["ticket"]["priority"] for r in rows)
        src = Counter(r["ticket"]["source"] for r in rows)
        top = [f"• {SOURCE_NAMES[r['ticket']['source']].split()[0]} {r['ticket']['source_id']} ({r['ticket']['priority']}, "
               f"{r['ticket'].get('account_name') or 'no account'}): {_age(r['age_h'])} old, target {_age(r['limit_h'])}"
               for r in rows[:5]]
        text = (f"*{len(rows)} of {len(waiting)} not-started tickets{scope} {'is' if len(waiting) == 1 else 'are'} past their first-response SLA* "
                f"(of {len(_open(tickets))} open in total).\n"
                f"By priority: {', '.join(f'{pr.get(p, 0)} {PRIORITY_NAMES[p]} ({p})' for p in PRIORITY_NAMES)}.\n"
                f"By system: {', '.join(f'{n} {SOURCE_NAMES[s]}' for s, n in sorted(src.items()))}.\n"
                f"Longest overdue:\n" + "\n".join(top) + "\n"
                "_Counted: open tickets nobody has started, older than the first-response target in policy (shorter for top accounts). "
                "Tickets in progress count as answered, because tickets do not record when the first response happened._\n" + stamp)
        return {"intent": intent, "text": text, "data": {"breached": len(rows), "waiting": len(waiting)}}

    if intent == "oldest":
        rows = sorted((t for t in _open(tickets) if _dt(t["created_at"])), key=lambda t: _dt(t["created_at"]))[:5]
        if not rows:
            return {"intent": intent, "text": f"There are no open tickets{scope}.\n{stamp}", "data": {"tickets": []}}
        lines = [f"• {SOURCE_NAMES[t['source']].split()[0]} {t['source_id']} ({t['priority']}, {t.get('account_name') or 'no account'}): "
                 f"{_age((as_of - _dt(t['created_at'])).total_seconds() / 3600)} old, {t['status'].replace('_', ' ')}" for t in rows]
        return {"intent": intent, "text": f"*The oldest open tickets{scope}*\n" + "\n".join(lines) + "\n" + stamp,
                "data": {"tickets": [t["uid"] for t in rows]}}

    if intent == "top_accounts":
        o = [t for t in _open(tickets) if t.get("account_id")]
        by = Counter(t["account_id"] for t in o)
        if not by:
            return {"intent": intent, "text": f"No open ticket{scope} is linked to an account.\n{stamp}", "data": {"accounts": []}}
        lines = []
        for aid, n in by.most_common(5):
            hi = sum(t["priority"] in ("P1", "P2") for t in o if t["account_id"] == aid)
            lines.append(f"• *{(accounts.get(aid) or {}).get('name', aid)}*: {n} open ({hi} P1/P2)")
        return {"intent": intent, "text": f"*Customers with the most open tickets{scope}*\n" + "\n".join(lines) + "\n" + stamp,
                "data": {"accounts": [a for a, _ in by.most_common(5)]}}

    if intent == "open_count" or (intent == "by_priority" and f["priority"]) or (intent == "by_source" and f["source"]):
        o = [t for t in _open(tickets) if not f["status"] or t["status"] == f["status"]]
        st = Counter(t["status"] for t in o)
        if f["status"]:
            head = f"*{_n(len(o))} {'in progress' if f['status'] == 'in_progress' else 'not started'}{scope}*, out of {len(tickets)} in total."
        else:
            head = (f"*{_n(len(o))} open{scope}* ({st.get('open', 0)} not started, {st.get('in_progress', 0)} in progress), "
                    f"out of {len(tickets)} in total.")
        detail = "" if f["priority"] or not o else f"\nBy priority: {_by_priority(o)}."
        if (scope or f["status"]) and 0 < len(o) <= 5:                 # few enough to simply show them
            detail += "\n" + "\n".join(_line(t, as_of) for t in sorted(o, key=lambda t: (t["priority"], t["created_at"] or "")))
        text = f"{head}{detail}\n{stamp}"
        return {"intent": intent, "text": text, "data": {"open": len(o), "total": len(tickets), "status": dict(st)}}

    if intent in ("resolved_recent", "new_recent"):
        start, end, label = _period(q, as_of)
        field = "resolved_at" if intent == "resolved_recent" else "created_at"
        rows = [t for t in tickets if (d := _dt(t[field])) and start <= d <= end]
        verb = ("was" if len(rows) == 1 else "were") + (" resolved" if intent == "resolved_recent" else " opened")
        when = label if label.startswith("yesterday") else f"in {label}"
        count = f"{len(rows)} ticket{'s' * (len(rows) != 1)}"
        src = Counter(t["source"] for t in rows)
        detail = ", ".join(f"{n} {SOURCE_NAMES[s]}" for s, n in sorted(src.items())) or "none"
        text = f"*{count} {verb}{scope} {when}.*\nBy system: {detail}.\nBy priority: {_by_priority(rows)}.\n{stamp}"
        return {"intent": intent, "text": text, "data": {"count": len(rows), "window": label}}

    if intent == "by_priority":
        o = _open(tickets)
        text = (f"*Open tickets by priority{scope}:* {_by_priority(o)}.\n"
                f"All tickets ever: {_by_priority(tickets)}.\n"
                "_Priorities are P1 critical, P2 high, P3 medium, P4 low; there is no separate severity field._\n" + stamp)
        return {"intent": intent, "text": text, "data": {"open": dict(Counter(t["priority"] for t in o)),
                                                         "all": dict(Counter(t["priority"] for t in tickets))}}

    if intent == "by_source":
        lines = []
        for s, name in SOURCE_NAMES.items():
            rows = [t for t in tickets if t["source"] == s]
            o = _open(rows)
            lines.append(f"• *{name}:* {len(rows)} in total, {len(o)} open ({sum(t['priority'] in ('P1', 'P2') for t in o)} P1/P2)")
        return {"intent": intent, "text": f"*Tickets by system{scope}*\n" + "\n".join(lines) + "\n" + stamp,
                "data": {s: sum(t["source"] == s for t in tickets) for s in SOURCE_NAMES}}

    if intent == "churn":
        risks = sorted(((churn_risk(a, tickets, as_of), a) for a in accounts.values()), key=lambda r: -r[0]["score"])
        if f["accounts"]:                                              # one customer: say its level even when it is low
            lines = [f"• *{a['name']}* is {r['level']} risk ({r['score']} of 100)" + "".join(f"\n   {x}" for x in r["reasons"][:4])
                     + ("" if r["reasons"] else "\n   No warning signs.") for r, a in risks if a["id"] in f["accounts"]]
            return {"intent": intent, "text": f"*Churn risk for {f['label']}*\n" + "\n".join(lines) + "\n" + stamp,
                    "data": {"accounts": [{"id": a["id"], "level": r["level"], "score": r["score"]} for r, a in risks if a["id"] in f["accounts"]]}}
        flagged = [(r, a) for r, a in risks if r["level"] in ("high", "medium")]
        if not flagged:
            return {"intent": intent, "text": f"No account is at medium or high churn risk right now.\n{stamp}", "data": {"accounts": []}}
        lines = [f"• *{a['name']}* is {r['level']} risk ({r['score']}) · {'managed by ' + r['owner'] if r['managed'] else 'no CSM, ' + str(r['owner'])}\n"
                 f"   {'; '.join(r['reasons'][:2])}" for r, a in flagged[:6]]
        high = sum(r["level"] == "high" for r, _ in flagged)
        return {"intent": intent, "text": f"*{high} account{'s' * (high != 1)} at high churn risk, {len(flagged) - high} at medium.*\n" + "\n".join(lines) + "\n" + stamp,
                "data": {"accounts": [{"id": a["id"], "level": r["level"], "score": r["score"]} for r, a in flagged]}}

    if intent == "release":
        impacts = sorted(release_impact(tickets, accounts, releases), key=lambda r: (-r["customer_count"], -r["bug_count"]))
        if not impacts:
            return {"intent": intent, "text": "No bug is traced to a release yet.\n" + stamp, "data": {"releases": []}}
        r = impacts[0]
        text = (f"*Release {r['release']}* introduced {r['bug_count']} bug{'s' * (r['bug_count'] != 1)} ({', '.join(b['key'] for b in r['bugs'])}), "
                f"affecting {r['customer_count']} customers (${r['arr_usd'] / 1000:,.0f}k ARR) through {r['report_count']} reports; "
                f"{r['open_reports']} still open, {r['open_bugs']} bug{'s' * (r['open_bugs'] != 1)} not fixed.\n"
                f"Customers: {', '.join(c['name'] for c in r['customers'])}.\n{stamp}")
        return {"intent": intent, "text": text, "data": {"release": r["release"], "customers": r["customer_count"]}}

    hello = "Hi! " if re.match(r"(?:hi|hello|hey|shalom|good (?:morning|afternoon|evening))\b", q) else ""
    return {"intent": "help", "text": hello + HELP, "data": {}}
