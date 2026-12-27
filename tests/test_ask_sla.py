"""'How many open tickets are past their SLA?' is answered from config/policy.yaml, never by a model."""
from datetime import datetime, timezone


from ticketsrc.ask import _intent, answer, sla_breaches

AS_OF = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)
SLA = {"first_response": {"P1": 1, "P2": 8, "P3": 48, "P4": 120},
       "first_response_top_account": {"P1": 1, "P2": 4, "P3": 24, "P4": 48}}


def t(sid, prio, hours_old, status="open", acc="A1", src="helpdesk"):
    created = datetime.fromtimestamp(AS_OF.timestamp() - hours_old * 3600, tz=timezone.utc).isoformat()
    return {"uid": f"{src}:{sid}", "source": src, "source_id": sid, "account_id": acc, "account_name": "Acme", "title": "x",
            "priority": prio, "status": status, "created_at": created, "resolved_at": None}


ACCOUNTS = {"A1": {"id": "A1", "name": "Acme", "tier": "standard"}, "A2": {"id": "A2", "name": "Big", "tier": "enterprise"}}
TOP = lambda a: bool(a and a.get("tier") == "enterprise")            # noqa: E731


def test_sla_questions_are_recognised_and_slack_is_not_sla():
    for q in ("how many tickets exceeded their sla?", "which tickets breached sla", "any overdue tickets", "sla breaches?"):
        assert _intent(q) == "sla", q
    assert _intent("who is in the slack channel?") != "sla"
    assert _intent("how many tickets are open?") == "open_count"


def test_only_not_started_tickets_past_their_target_count():
    rows = [t("a", "P2", 9), t("b", "P2", 7), t("c", "P2", 50, status="in_progress"), t("d", "P3", 49), t("e", "P1", 2, status="resolved")]
    got = {r["ticket"]["source_id"] for r in sla_breaches(rows, ACCOUNTS, AS_OF, SLA, TOP)}
    assert got == {"a", "d"}                     # b is inside 8h, c was answered, e is resolved


def test_top_accounts_get_the_shorter_target():
    rows = [t("x", "P2", 5, acc="A1"), t("y", "P2", 5, acc="A2")]
    got = {r["ticket"]["source_id"] for r in sla_breaches(rows, ACCOUNTS, AS_OF, SLA, TOP)}
    assert got == {"y"}


def test_answer_text_and_missing_config():
    rows = [t("a", "P2", 30), t("b", "P4", 1)]
    r = answer("how many open tickets exceeded their SLA?", rows, ACCOUNTS, AS_OF, sla=SLA, is_top=TOP)
    assert r["intent"] == "sla" and r["data"] == {"breached": 1, "waiting": 2} and "1 of 2" in r["text"]
    none = answer("any overdue?", rows, ACCOUNTS, AS_OF, sla=None)
    assert none["intent"] == "sla" and "not configured" in none["text"]
    ok = answer("any sla breaches?", [t("b", "P4", 1)], ACCOUNTS, AS_OF, sla=SLA, is_top=TOP)
    assert ok["data"] == {"breached": 0} and "No open ticket" in ok["text"]
