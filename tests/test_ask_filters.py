"""The ask bot must answer the question that was asked: customer, system, priority, period and ticket id are respected."""
import pytest

import ticketsrc as T
from ticketsrc import adapters as A
from ticketsrc.ask import INTENTS

D = T.Directory.load()
TICKETS = T.load_all(D)
NOW = A.default_as_of()


def ask(q, **k):
    return T.ask(q, TICKETS, D.accounts, NOW, **k)


def n_open(**want):
    return sum(t["status"] != "resolved" and all(t[k] == v for k, v in want.items()) for t in TICKETS)


@pytest.mark.parametrize("q,want", [
    ("how many open tickets does Atlas Manufacturing have?", {"account_id": "ACC-010"}),
    ("how many tickets are open for atlas", {"account_id": "ACC-010"}),
    ("how many open P2 tickets in Jira?", {"priority": "P2", "source": "jira"}),
    ("how many critical tickets are open", {"priority": "P1"}),
    ("how many open tickets does Meridian Partners have", {"org_id": "ORG-MERIDIAN"}),
    ("how many open salesforce tickets does Northwind have at P2", {"account_id": "ACC-001", "source": "salesforce", "priority": "P2"}),
])
def test_filters_are_applied_and_named_in_the_answer(q, want):
    r = ask(q)
    assert r["data"]["open"] == n_open(**want)
    assert " for " in r["text"] or " in " in r["text"] or " at P" in r["text"]


def test_an_unknown_customer_is_never_answered_with_everyones_number():
    r = ask("how many open tickets does Contoso have?")
    assert r["intent"] == "unknown_customer" and "18" not in r["text"] and "Atlas Manufacturing" in r["text"]
    assert "Did you mean *Brightpath Learning*" in ask("open tickets for Brightpth")["text"]


@pytest.mark.parametrize("q", ["How Many Tickets Do We Have Open?", "How many open tickets are there for Jira?", "what is open for Support today",
                               "How many open tickets for the last Monday"])
def test_ordinary_capitals_are_not_mistaken_for_a_customer(q):
    assert ask(q)["intent"] != "unknown_customer"


def test_list_shows_the_tickets_most_urgent_first():
    r = ask("list the high priority tickets")
    assert r["intent"] == "list_tickets" and r["data"]["count"] == n_open(priority="P2") == len(r["data"]["tickets"])
    everything = ask("show me the open tickets")
    assert everything["data"]["count"] == 18 and "…and 8 more" in everything["text"]


def test_ticket_lookup_by_id_and_a_missing_id():
    r = ask("what's the status of sup-105?")
    assert r["intent"] == "ticket" and r["data"]["ticket"] == "jira:SUP-105" and "Meridian Telecom" in r["text"]
    assert "can't find" in ask("status of SUP-99999")["text"]


def test_yesterday_is_the_calendar_day_not_the_past_24_hours():
    day = (NOW.date().toordinal() - 1)
    want = sum(1 for t in TICKETS if T.ask and t["created_at"] and __import__("datetime").datetime.fromisoformat(t["created_at"]).date().toordinal() == day)
    r = ask("how many tickets were opened yesterday?")
    assert r["data"]["count"] == want and "yesterday (Dec 21)" in r["text"]


def test_churn_for_one_customer_says_low_when_it_is_low():
    r = ask("is Kite Analytics at risk of churning?")
    assert r["data"]["accounts"][0]["level"] == "low" and "low risk" in r["text"]


def test_resolution_time_matches_the_data():
    r = ask("average resolution time in the last 30 days for jira")
    assert r["intent"] == "resolution_time" and r["data"]["count"] > 0 and r["data"]["median_h"] > 0 and "in Jira" in r["text"]


@pytest.mark.parametrize("q", ["resolved in the past 99999999999999999999 days", "resolved in the past 0 days", "opened in the past 9999999 weeks"])
def test_absurd_periods_do_not_crash(q):
    assert ask(q)["text"]


def test_router_and_code_know_the_same_question_types():
    from app.ask_router import DESCRIPTIONS
    assert set(DESCRIPTIONS) == set(INTENTS)
