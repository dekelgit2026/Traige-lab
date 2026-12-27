"""Plain-language questions about the tickets (ticketsrc.ask): counted by code, read-only, never a crash."""
import pytest

import ticketsrc as T
from ticketsrc import adapters as A

D = T.Directory.load()
TICKETS = T.load_all(D)
NOW = A.default_as_of()


def ask(q):
    return T.ask(q, TICKETS, D.accounts, NOW)


def test_open_count_matches_the_data():
    r = ask("How many open tickets do we currently have?")
    assert r["intent"] == "open_count"
    assert r["data"]["open"] == sum(t["status"] != "resolved" for t in TICKETS) == 18
    assert "*18 tickets are open*" in r["text"]


def test_resolved_in_the_past_24_hours_uses_the_dataset_clock():
    r = ask("how many tickets have been resolved in the past 24h?")
    assert r["intent"] == "resolved_recent" and r["data"]["count"] == 0 and "24 hours" in r["text"]
    week = ask("how many tickets were resolved in the last 7 days")
    assert week["data"]["count"] > 0 and "7 days" in week["text"]


def test_priority_breakdown_names_the_levels_and_says_there_is_no_severity_field():
    r = ask("how many low, med, high severity tickets do we have?")
    assert r["intent"] == "by_priority"
    assert r["data"]["all"] == {"P1": 2, "P2": 71, "P3": 149, "P4": 86} and "no separate severity field" in r["text"]


def test_churn_question_lists_flagged_accounts_with_reasons():
    r = ask("which accounts are at risk of churning?")
    assert r["intent"] == "churn" and [a["id"] for a in r["data"]["accounts"]] == ["ACC-003", "ACC-010", "ACC-001"]
    assert "Brightpath" in r["text"] and "recurring issue" in r["text"]


def test_release_question_points_at_the_digest_regression():
    r = ask("which release caused the most bugs?")
    assert r["intent"] == "release" and r["data"]["release"] == "4.2.0" and r["data"]["customers"] == 5


def test_by_source_totals():
    r = ask("which tickets come from jira vs salesforce?")
    assert r["intent"] == "by_source" and sum(r["data"].values()) == len(TICKETS)


@pytest.mark.parametrize("q", ["", "   ", "tell me a joke", "<@U123> hello", "x" * 5000, "DROP TABLE tickets; --", "<!here> open"])
def test_unknown_or_hostile_input_gets_help_or_a_normal_answer_never_an_error(q):
    r = ask(q)
    assert r["text"] and "<!here>" not in r["text"] and r["intent"] in {"help", "open_count"}


def test_a_leading_slack_mention_is_ignored():
    assert ask("<@U0ASK> how many tickets are open?")["intent"] == "open_count"


def test_answers_carry_no_email_addresses():
    for q in ("open tickets", "churn risk", "by source", "release", "resolved in the past 7 days", "priority"):
        assert "@" not in ask(q)["text"]
